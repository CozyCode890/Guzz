//! Native Rust + ONNX Runtime (`ort`) speaker diarization pipeline.
//!
//! Runs `pyannote/segmentation-3.0` + `3dspeaker/campplus_zh_en_advanced` on DirectML / CUDA / CPU:
//! - Dynamically loads `onnxruntime.dll` (and `DirectML.dll`) from `runtime/diarization`.
//! - Builds ONNX sessions per run; drops the segmentation sessions right after segmentation and the embedding sessions
//!   right after the embedding step (no session kept between files: their ORT arena memory would stay resident).
//! - Batches 10s sliding windows (`[32, 1, 160000]`) for high-throughput GPU segmentation.
//! - Extracts clean single-speaker audio per `(chunk, local_speaker)`, computes 80-dim Kaldi Fbank in parallel via Rayon,
//!   and runs bucket-batched CAM++ inference (`[B, T_bucket, 80]`) on GPU or multi-session Rayon workers on CPU.
//! - Reconstructs frame-level speaker counts and exclusive speaker turns matching `pyannote` 4.0.

use crate::diarization::clustering::{ClusterConfig, EMB_DIM, LinkageMethod, cluster_chunk_embeddings};
use crate::diarization::fbank::{NUM_BINS, SAMPLE_RATE, compute_fbank_cmvn};
use ort::environment::Environment;
use ort::ep::{self, ExecutionProvider};
use ort::session::Session;
use ort::session::builder::GraphOptimizationLevel;
use ort::value::TensorRef;
use rayon::prelude::*;
use serde::Serialize;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};
use std::time::Instant;

const WINDOW_SAMPLES: usize = 160_000; // 10.0s @ 16 kHz
const SEG_FRAMES: usize = 589;
const SEG_CLASSES: usize = 7;
const RF_SIZE: usize = 991;
const RF_SHIFT: usize = 270;
const SEG_BATCH: usize = 32;

/// Powerset class -> `[spk0, spk1, spk2]` binary lookup (`num_speakers = 3, max_set_size = 2`).
const POWERSET_MAP: [[u8; 3]; SEG_CLASSES] = [
    [0, 0, 0], // 0: silence
    [1, 0, 0], // 1: {0}
    [0, 1, 0], // 2: {1}
    [0, 0, 1], // 3: {2}
    [1, 1, 0], // 4: {0, 1}
    [1, 0, 1], // 5: {0, 2}
    [0, 1, 1], // 6: {1, 2}
];

#[derive(Clone, Debug, Serialize)]
pub struct TurnSegment {
    pub bat_dau: f64,
    pub ket_thuc: f64,
    pub nguoi_noi: String,
}

#[derive(Clone, Debug, Serialize)]
pub struct DiarizationOutput {
    pub model: String,
    pub thiet_bi: String,
    pub gpu: Option<String>,
    pub thoi_luong_giay: f64,
    pub giay_xu_ly: f64,
    pub so_nguoi: usize,
    pub doan: Vec<TurnSegment>,
}

#[derive(Clone, Debug)]
pub struct DiarizeParams {
    pub runtime_dir: PathBuf,
    pub seg_model: PathBuf,
    pub emb_model: PathBuf,
    pub cache_path: Option<PathBuf>,
    pub device: String, // "auto", "gpu", "dml", "cuda", "cpu"
    pub threads: usize, // 0 = auto
    pub window_shift_ratio: f64,
    pub min_duration_on: f64,
    pub min_duration_off: f64,
    pub emb_batch_size: usize,
    pub cluster: ClusterConfig,
}

impl Default for DiarizeParams {
    fn default() -> Self {
        Self {
            runtime_dir: PathBuf::new(),
            seg_model: PathBuf::new(),
            emb_model: PathBuf::new(),
            cache_path: None,
            device: "auto".to_string(),
            threads: 0,
            window_shift_ratio: 0.1,
            min_duration_on: 0.0,
            min_duration_off: 0.0,
            emb_batch_size: 16,
            cluster: ClusterConfig::default(),
        }
    }
}

#[derive(Debug)]
pub enum PipelineError {
    Stopped,
    Env(String),
    Runtime(String),
}

impl std::fmt::Display for PipelineError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PipelineError::Stopped => write!(f, "STOPPED"),
            PipelineError::Env(m) => write!(f, "ENV_ERROR|{m}"),
            PipelineError::Runtime(m) => write!(f, "{m}"),
        }
    }
}

/// Nạp sẵn các DLL của `runtime_dir` theo đường dẫn đầy đủ trước `ort::init_from`.
///
/// Không dùng `SetDllDirectoryW` hay chèn vào PATH: cả hai đổi đường tìm DLL của cả tiến trình và (PATH) truyền sang
/// tiến trình con (worker pyannote, ffmpeg), khiến chúng hoặc DLL nạp sau có thể nạp nhầm onnxruntime.dll / DirectML.dll.
/// Ở đây mỗi DLL được nạp bằng `LoadLibraryExW(.., LOAD_WITH_ALTERED_SEARCH_PATH)`: phụ thuộc của nó được tìm trong
/// chính thư mục chứa nó; khi onnxruntime.dll import theo tên, trình nạp dùng module đã nạp. Handle giữ suốt đời tiến
/// trình (không FreeLibrary).
#[cfg(windows)]
fn preload_runtime_dlls(dir: &Path) -> Result<(), String> {
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn LoadLibraryExW(lpLibFileName: *const u16, hFile: *mut core::ffi::c_void, dwFlags: u32)
        -> *mut core::ffi::c_void;
        fn GetLastError() -> u32;
    }
    const LOAD_WITH_ALTERED_SEARCH_PATH: u32 = 0x0000_0008;
    use std::os::windows::ffi::OsStrExt;
    // Phụ thuộc trước, onnxruntime.dll sau cùng (bắt buộc có; hai cái kia có thì nạp).
    for (name, required) in [
        ("DirectML.dll", false),
        ("onnxruntime_providers_shared.dll", false),
        (ORT_LIB, true),
    ] {
        let path = dir.join(name);
        if !path.is_file() {
            if required {
                return Err(format!("Không tìm thấy {}", path.display()));
            }
            continue;
        }
        let wide: Vec<u16> = path.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
        let handle = unsafe { LoadLibraryExW(wide.as_ptr(), std::ptr::null_mut(), LOAD_WITH_ALTERED_SEARCH_PATH) };
        if handle.is_null() {
            let code = unsafe { GetLastError() };
            return Err(format!("Không nạp được {} (mã lỗi Windows {code})", path.display()));
        }
    }
    Ok(())
}

#[cfg(not(windows))]
fn preload_runtime_dlls(_dir: &Path) -> Result<(), String> {
    Ok(())
}

/// Query primary hardware GPU name via DXGI on Windows (zero subprocess overhead).
#[cfg(windows)]
pub fn detect_gpu_name() -> Option<String> {
    #[repr(C)]
    struct GUID {
        data1: u32,
        data2: u16,
        data3: u16,
        data4: [u8; 8],
    }
    #[repr(C)]
    struct LUID {
        low: u32,
        high: i32,
    }
    #[repr(C)]
    struct DXGI_ADAPTER_DESC1 {
        description: [u16; 128],
        vendor_id: u32,
        device_id: u32,
        sub_sys_id: u32,
        revision: u32,
        dedicated_video_memory: usize,
        dedicated_system_memory: usize,
        shared_system_memory: usize,
        adapter_luid: LUID,
        flags: u32,
    }
    #[repr(C)]
    struct IDXGIAdapter1Vtbl {
        // IUnknown (3) + IDXGIObject (4) + IDXGIAdapter (3) + GetDesc1 (1)
        pad: [*const (); 10],
        get_desc1: unsafe extern "system" fn(*mut IDXGIAdapter1, *mut DXGI_ADAPTER_DESC1) -> i32,
    }
    #[repr(C)]
    struct IDXGIAdapter1 {
        vtbl: *const IDXGIAdapter1Vtbl,
    }
    #[repr(C)]
    struct IDXGIFactory1Vtbl {
        // IUnknown: QueryInterface, AddRef, Release
        query_interface: *const (),
        add_ref: *const (),
        release: unsafe extern "system" fn(*mut IDXGIFactory1) -> u32,
        // IDXGIObject (4) + IDXGIFactory (5) = 9 methods before EnumAdapters1
        pad: [*const (); 9],
        enum_adapters1: unsafe extern "system" fn(*mut IDXGIFactory1, u32, *mut *mut IDXGIAdapter1) -> i32,
    }
    #[repr(C)]
    struct IDXGIFactory1 {
        vtbl: *const IDXGIFactory1Vtbl,
    }

    #[link(name = "dxgi")]
    unsafe extern "system" {
        fn CreateDXGIFactory1(riid: *const GUID, pp_factory: *mut *mut IDXGIFactory1) -> i32;
    }

    const IID_IDXGIFACTORY1: GUID = GUID {
        data1: 0x770aae78,
        data2: 0xf26f,
        data3: 0x4dba,
        data4: [0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87],
    };
    const DXGI_ADAPTER_FLAG_SOFTWARE: u32 = 2;

    unsafe {
        let mut factory: *mut IDXGIFactory1 = std::ptr::null_mut();
        if CreateDXGIFactory1(&IID_IDXGIFACTORY1, &mut factory) < 0 || factory.is_null() {
            return None;
        }
        let mut best_name: Option<String> = None;
        let mut best_vram: usize = 0;
        let mut idx = 0u32;
        loop {
            let mut adapter: *mut IDXGIAdapter1 = std::ptr::null_mut();
            let hr = ((*(*factory).vtbl).enum_adapters1)(factory, idx, &mut adapter);
            if hr < 0 || adapter.is_null() {
                break;
            }
            let mut desc: DXGI_ADAPTER_DESC1 = std::mem::zeroed();
            if ((*(*adapter).vtbl).get_desc1)(adapter, &mut desc) >= 0 && (desc.flags & DXGI_ADAPTER_FLAG_SOFTWARE) == 0 {
                let len = desc.description.iter().position(|&c| c == 0).unwrap_or(128);
                let name = String::from_utf16_lossy(&desc.description[..len]).trim().to_string();
                if !name.is_empty() && (best_name.is_none() || desc.dedicated_video_memory > best_vram) {
                    best_vram = desc.dedicated_video_memory;
                    best_name = Some(name);
                }
            }
            // Release adapter (IUnknown::Release is vtbl slot 2)
            let release_fn: unsafe extern "system" fn(*mut IDXGIAdapter1) -> u32 =
                std::mem::transmute((*(*adapter).vtbl).pad[2]);
            release_fn(adapter);
            idx += 1;
        }
        ((*(*factory).vtbl).release)(factory);
        best_name
    }
}

#[cfg(not(windows))]
pub fn detect_gpu_name() -> Option<String> {
    None
}

/// Chỉ nhớ môi trường ORT khi khởi tạo thành công; lần nạp hỏng không bị nhớ, lần gọi sau thử lại.
static ORT_ENV: OnceLock<(Environment, PathBuf)> = OnceLock::new();
/// Tuần tự hoá các lần khởi tạo ORT (chỉ một luồng thử nạp tại một thời điểm).
static ORT_INIT_LOCK: Mutex<()> = Mutex::new(());

#[cfg(windows)]
const ORT_LIB: &str = "onnxruntime.dll";
#[cfg(not(windows))]
const ORT_LIB: &str = "libonnxruntime.so";

pub(crate) fn get_ort_env(runtime_dir: &Path) -> Result<&'static Environment, PipelineError> {
    if let Some((env, _)) = ORT_ENV.get() {
        return Ok(env);
    }
    let mut dll_path = runtime_dir.join(ORT_LIB);
    // Android: libonnxruntime.so của AAR sherpa-onnx nằm trong APK; thư mục lib của app có thì dùng, không thì để trình
    // nạp tìm theo tên.
    if cfg!(target_os = "android") && !dll_path.is_file() {
        dll_path = PathBuf::from(ORT_LIB);
    } else if !dll_path.is_file() {
        return Err(PipelineError::Env(format!(
            "Không tìm thấy thư viện ONNX Runtime tại: {}. Hãy chạy install.ps1 -Diarization.",
            dll_path.display()
        )));
    }
    let _init_guard = ORT_INIT_LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    if let Some((env, _)) = ORT_ENV.get() {
        return Ok(env);
    }
    preload_runtime_dlls(runtime_dir).map_err(PipelineError::Env)?;
    let builder = ort::init_from(&dll_path)
        .map_err(|e| PipelineError::Env(format!("Không nạp được onnxruntime.dll: {e}")))?;
    let env = builder
        .with_name("guzz-diarization")
        .build()
        .map_err(|e| PipelineError::Env(format!("Không khởi tạo được môi trường ONNX Runtime: {e}")))?;
    env.set_log_level(ort::logging::LogLevel::Error);
    let (env, _) = ORT_ENV.get_or_init(|| (env, dll_path));
    Ok(env)
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum ActiveBackend {
    Cuda,
    DirectML,
    Cpu,
}

impl ActiveBackend {
    fn as_str(self) -> &'static str {
        match self {
            ActiveBackend::Cuda => "cuda",
            ActiveBackend::DirectML => "dml",
            ActiveBackend::Cpu => "cpu",
        }
    }
}

/// Hai lần tách người nói chạy cùng lúc thì lần sau chờ lần trước (như khi còn giữ session chung). Khoá không bảo vệ dữ
/// liệu nào nên lần chạy trước có panic (khoá "poisoned") thì lần sau vẫn chạy tiếp.
static RUN_LOCK: Mutex<()> = Mutex::new(());

fn build_single_session(
    env: &Environment,
    model_path: &Path,
    backend: ActiveBackend,
    intra_threads: usize,
) -> Result<Session, String> {
    let mut builder = Session::builder(env).map_err(|e| e.to_string())?;
    builder = builder
        .with_optimization_level(GraphOptimizationLevel::All)
        .unwrap_or_else(|e| e.recover());

    match backend {
        #[cfg(not(windows))]
        ActiveBackend::Cuda | ActiveBackend::DirectML => {
            return Err(format!("{} chỉ có trên Windows", backend.as_str()));
        }
        #[cfg(windows)]
        ActiveBackend::Cuda => {
            let ep = ep::CUDA::default().with_device_id(0);
            ep.register(&mut builder).map_err(|e| format!("CUDA không khả dụng: {e}"))?;
        }
        #[cfg(windows)]
        ActiveBackend::DirectML => {
            builder = builder.with_memory_pattern(false).unwrap_or_else(|e| e.recover());
            builder = builder.with_parallel_execution(false).unwrap_or_else(|e| e.recover());
            let ep = ep::DirectML::default()
                .with_device_filter(ep::directml::DeviceFilter::Gpu)
                .with_performance_preference(ep::directml::PerformancePreference::HighPerformance);
            ep.register(&mut builder).map_err(|e| format!("DirectML không khả dụng: {e}"))?;
        }
        ActiveBackend::Cpu => {
            builder = builder
                .with_intra_threads(intra_threads.max(1))
                .unwrap_or_else(|e| e.recover());
            builder = builder.with_inter_threads(1).unwrap_or_else(|e| e.recover());
            // Giữ arena CPU: tắt thì mỗi lần chạy xin / trả lại từng khối lớn, tách giọng chậm 2–3 lần trên Android (đo
            // trên máy ảo). Vùng nhớ arena giữ đến khi thả session, nên session segmentation được thả ngay sau bước của
            // nó, và mọi session thả sau bước embedding. Tắt memory pattern: ORT lưu kế hoạch bộ nhớ theo từng hình dạng
            // đầu vào, mà CAM++ nhận độ dài khác nhau mỗi lần (có arena mà bật pattern thì đỉnh RAM cao hơn ~700 MB, không
            // nhanh hơn). Kết quả không đổi.
            ep::CPU::default()
                .with_arena_allocator(true)
                .register(&mut builder)
                .map_err(|e| format!("Không cấu hình được CPU EP: {e}"))?;
            builder = builder.with_memory_pattern(false).unwrap_or_else(|e| e.recover());
        }
    }

    builder
        .commit_from_file(model_path)
        .map_err(|e| format!("Không nạp được model {}: {e}", model_path.display()))
}

fn build_sessions(
    env: &Environment,
    seg_model: &Path,
    emb_model: &Path,
    device_req: &str,
    threads: usize,
) -> Result<(ActiveBackend, Vec<Session>, Vec<Session>), PipelineError> {
    for p in [seg_model, emb_model] {
        if !p.is_file() {
            return Err(PipelineError::Env(format!(
                "Không tìm thấy tệp model ONNX: {}. Hãy chạy install.ps1 -Diarization.",
                p.display()
            )));
        }
    }

    let hw = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(8);
    let total_threads = if threads > 0 { threads } else { hw };

    let candidates: Vec<(ActiveBackend, bool)> = match device_req.trim().to_ascii_lowercase().as_str() {
        "cpu" => vec![(ActiveBackend::Cpu, true)],
        "cuda" => vec![(ActiveBackend::Cuda, false), (ActiveBackend::DirectML, true)],
        "dml" | "directml" => vec![(ActiveBackend::DirectML, true)],
        "gpu" => vec![(ActiveBackend::Cuda, false), (ActiveBackend::DirectML, true)],
        _ => {
            // "auto": try CUDA -> DirectML -> CPU
            vec![
                (ActiveBackend::Cuda, false),
                (ActiveBackend::DirectML, false),
                (ActiveBackend::Cpu, true),
            ]
        }
    };
    // Android / Linux: chỉ CPU (không có CUDA / DirectML).
    #[cfg(not(windows))]
    let candidates: Vec<(ActiveBackend, bool)> = {
        let _ = candidates;
        vec![(ActiveBackend::Cpu, true)]
    };

    let build_cpu_pool = |model: &Path| -> Result<Vec<Session>, String> {
        let (n_workers, intra) = cpu_pool_shape(total_threads);
        let mut pool = Vec::with_capacity(n_workers);
        for _ in 0..n_workers {
            pool.push(build_single_session(env, model, ActiveBackend::Cpu, intra)?);
        }
        Ok(pool)
    };

    let mut last_err = String::new();
    for (backend, must_succeed) in candidates {
        match backend {
            ActiveBackend::Cuda => {
                let seg_res = build_single_session(env, seg_model, ActiveBackend::Cuda, 2);
                let emb_res = build_single_session(env, emb_model, ActiveBackend::Cuda, 2);
                if let (Ok(mut seg_s), Ok(mut emb_s)) = (seg_res, emb_res) {
                    let dummy_seg = [0.0f32; 16_000];
                    let dummy_emb = vec![0.0f32; 256 * NUM_BINS];
                    let ok1 = TensorRef::from_array_view(([1usize, 1, 16_000], &dummy_seg[..]))
                        .and_then(|t| seg_s.run(ort::inputs![t]))
                        .is_ok();
                    let ok2 = TensorRef::from_array_view(([1usize, 256, NUM_BINS], &dummy_emb[..]))
                        .and_then(|t| emb_s.run(ort::inputs![t]))
                        .is_ok();
                    if ok1 && ok2 {
                        return Ok((ActiveBackend::Cuda, vec![seg_s], vec![emb_s]));
                    }
                }
                last_err = "CUDA không khả dụng.".to_string();
                if must_succeed {
                    return Err(PipelineError::Env(last_err));
                }
            }
            ActiveBackend::DirectML => {
                // `segmentation-3.0` is a tiny 4-layer BiLSTM (589 steps): DirectML unrolls recurrent ops slowly (~15x slower than AVX2 CPU),
                // whereas `campplus` is pure Conv2D/TDNN and flies on DirectML GPU!
                // So DirectML mode runs parallel AVX2 CPU sessions for BiLSTM segmentation + DirectML GPU session for CAM++ embeddings!
                let dummy_emb = vec![0.0f32; 256 * NUM_BINS];
                match build_single_session(env, emb_model, ActiveBackend::DirectML, 2) {
                    Ok(mut emb_s) => {
                        let ok = TensorRef::from_array_view(([1usize, 256, NUM_BINS], &dummy_emb[..]))
                            .and_then(|t| emb_s.run(ort::inputs![t]))
                            .is_ok();
                        if ok {
                            let seg_pool = build_cpu_pool(seg_model).map_err(PipelineError::Env)?;
                            return Ok((ActiveBackend::DirectML, seg_pool, vec![emb_s]));
                        }
                        last_err = "DirectML không thực thi được đồ thị CAM++.".to_string();
                    }
                    Err(e) => {
                        last_err = e;
                    }
                }
                if must_succeed {
                    return Err(PipelineError::Env(last_err));
                }
            }
            ActiveBackend::Cpu => {
                let seg_pool = build_cpu_pool(seg_model).map_err(PipelineError::Env)?;
                let emb_pool = build_cpu_pool(emb_model).map_err(PipelineError::Env)?;
                return Ok((ActiveBackend::Cpu, seg_pool, emb_pool));
            }
        }
    }

    Err(PipelineError::Env(last_err))
}

/// (số session, số luồng intra mỗi session) cho một model trên CPU: `threads / 4` session (1..=4).
fn cpu_pool_shape(total_threads: usize) -> (usize, usize) {
    let total_threads = total_threads.max(1);
    let n_workers = (total_threads / 4).clamp(1, 4);
    (n_workers, (total_threads / n_workers).max(1))
}

/// Khung toàn cục của khung 0 trong cửa sổ `c`: `rint(c * step / RF_SHIFT)` (làm tròn nửa về số chẵn như `np.rint`
/// trong pyannote), khung `f` của cửa sổ ứng với khung toàn cục `chunk_frame_offset(c, step) + f`.
#[inline]
fn chunk_frame_offset(c: usize, step_samples: usize) -> usize {
    let num = c * step_samples;
    let q = num / RF_SHIFT;
    let twice_rem = 2 * (num % RF_SHIFT);
    if twice_rem > RF_SHIFT || (twice_rem == RF_SHIFT && q % 2 == 1) {
        q + 1
    } else {
        q
    }
}

/// Khung có người nói khi `rint(count_sum / count_hits) >= 1`; `np.rint(0.5) = 0` nên trung bình đúng 0,5 là im lặng,
/// tức điều kiện là trung bình > 0,5 (so bằng số nguyên, không qua số thực).
#[inline]
fn frame_has_speech(count_sum: u32, count_hits: u16) -> bool {
    count_hits > 0 && 2 * (count_sum as u64) > count_hits as u64
}

/// Đếm số người nói theo khung toàn cục (trung bình trên các cửa sổ phủ khung đó) và trả khung nào có người nói.
fn frame_speech_activity(seg_binary: &[[[u8; 3]; SEG_FRAMES]], step_samples: usize, total_frames: usize) -> Vec<bool> {
    let mut count_sum = vec![0u32; total_frames];
    let mut count_hits = vec![0u16; total_frames];
    for (c, chunk_seg) in seg_binary.iter().enumerate() {
        let base = chunk_frame_offset(c, step_samples);
        for (f, frame) in chunk_seg.iter().enumerate() {
            let gf = base + f;
            if gf >= total_frames {
                break;
            }
            count_sum[gf] += (frame[0] + frame[1] + frame[2]) as u32;
            count_hits[gf] += 1;
        }
    }
    (0..total_frames).map(|gf| frame_has_speech(count_sum[gf], count_hits[gf])).collect()
}

#[derive(Serialize)]
pub struct EnvCheckInfo {
    pub ok: bool,
    pub ort_version: String,
    pub thiet_bi: String,
    pub gpu: Option<String>,
    pub seg_model: String,
    pub emb_model: String,
}

pub fn check_environment(params: &DiarizeParams) -> Result<EnvCheckInfo, PipelineError> {
    let env = get_ort_env(&params.runtime_dir)?;
    let (backend, seg_sessions, mut emb_sessions) = build_sessions(
        env,
        &params.seg_model,
        &params.emb_model,
        &params.device,
        params.threads,
    )?;

    // Also smoke-test CAM++ on `[1, 256, 80]` (CAM++ AveragePool kernel=100 after stride-2 requires T >= 200 on DirectML)
    let dummy_fbank = vec![0.0f32; 256 * NUM_BINS];
    let t = TensorRef::from_array_view(([1usize, 256, NUM_BINS], &dummy_fbank[..]))
        .map_err(|e| PipelineError::Runtime(e.to_string()))?;
    emb_sessions[0]
        .run(ort::inputs![t])
        .map_err(|e| PipelineError::Env(format!("Model embedding kiểm tra thất bại: {e}")))?;

    // Không giữ session lại cho lần tách người nói sau (mỗi lần chạy tự dựng rồi thả, xem run_diarization_pipeline).
    drop(seg_sessions);
    drop(emb_sessions);
    let gpu = detect_gpu_name();

    Ok(EnvCheckInfo {
        ok: true,
        ort_version: format!("1.{}", ort::MINOR_VERSION),
        thiet_bi: backend.as_str().to_string(),
        gpu,
        seg_model: params
            .seg_model
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default(),
        emb_model: params
            .emb_model
            .file_name()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_default(),
    })
}

/// Quantize Fbank frame length to a small set of bucket sizes (`>= 256` so CAM++ stride-2 + AveragePool(100) runs on DirectML).
#[inline]
fn bucket_frame_len(frames: usize) -> usize {
    for &b in &[256usize, 384, 512, 768, 1000] {
        if frames <= b {
            return b;
        }
    }
    frames
}

/// Tile `[orig_frames, 80]` cyclically into `[target_frames, 80]` so stats-pooling mean & variance stay invariant!
fn tile_fbank_into(src: &[f32], orig_frames: usize, target_frames: usize, dst: &mut [f32]) {
    debug_assert_eq!(src.len(), orig_frames * NUM_BINS);
    debug_assert_eq!(dst.len(), target_frames * NUM_BINS);
    if orig_frames >= target_frames {
        dst.copy_from_slice(&src[..target_frames * NUM_BINS]);
        return;
    }
    let full_copies = target_frames / orig_frames;
    let rem_frames = target_frames % orig_frames;
    let src_bytes = orig_frames * NUM_BINS;
    for c in 0..full_copies {
        dst[c * src_bytes..(c + 1) * src_bytes].copy_from_slice(src);
    }
    if rem_frames > 0 {
        dst[full_copies * src_bytes..].copy_from_slice(&src[..rem_frames * NUM_BINS]);
    }
}

/// Extract clean single-speaker audio for `(chunk, local_speaker)` from `samples`.
fn extract_speaker_waveform(
    samples: &[f32],
    chunk_start: usize,
    seg_chunk: &[[u8; 3]], // length = SEG_FRAMES
    spk: usize,
) -> (u16, u16, Vec<f32>) {
    let mut active_cnt = 0u16;
    let mut clean_cnt = 0u16;
    for frame in seg_chunk {
        if frame[spk] == 1 {
            active_cnt += 1;
            if frame[0] + frame[1] + frame[2] == 1 {
                clean_cnt += 1;
            }
        }
    }
    if active_cnt == 0 {
        return (0, 0, Vec::new());
    }

    // Prefer non-overlapping speech frames if at least ~0.4s (24 frames) is available (`pyannote` `exclude_overlap = true`)
    let use_clean_only = clean_cnt >= 24;
    let chunk_end = (chunk_start + WINDOW_SAMPLES).min(samples.len());
    if chunk_start >= chunk_end {
        return (active_cnt, clean_cnt, Vec::new());
    }
    let chunk_slice = &samples[chunk_start..chunk_end];
    let avail = chunk_slice.len();

    let mut wav = Vec::with_capacity((active_cnt as usize) * RF_SHIFT);
    let mut run_start: Option<usize> = None;

    for (f, frame) in seg_chunk.iter().enumerate() {
        let keep = if use_clean_only {
            frame[spk] == 1 && (frame[0] + frame[1] + frame[2] == 1)
        } else {
            frame[spk] == 1
        };
        if keep {
            if run_start.is_none() {
                run_start = Some(f);
            }
        } else if let Some(f0) = run_start.take() {
            let s0 = (f0 * RF_SHIFT).min(avail);
            let s1 = ((f * RF_SHIFT) + RF_SIZE / 2).min(avail);
            if s1 > s0 {
                wav.extend_from_slice(&chunk_slice[s0..s1]);
            }
        }
    }
    if let Some(f0) = run_start {
        let s0 = (f0 * RF_SHIFT).min(avail);
        let s1 = ((SEG_FRAMES * RF_SHIFT) + RF_SIZE / 2).min(avail);
        if s1 > s0 {
            wav.extend_from_slice(&chunk_slice[s0..s1]);
        }
    }

    // Pad ultra-short bursts (50ms..250ms) by repeating so TDNN context window (>= 400 samples) works cleanly
    if wav.len() >= 800 && wav.len() < 4000 {
        let base = wav.clone();
        while wav.len() < 4000 {
            wav.extend_from_slice(&base);
        }
        wav.truncate(4000);
    }

    (active_cnt, clean_cnt, wav)
}

const CACHE_MAGIC: &[u8; 8] = b"GUZZDF01";

struct ExtractedFeatures {
    total_samples: usize,
    step_samples: usize,
    num_chunks: usize,
    backend_str: String,
    gpu_name: Option<String>,
    seg_binary: Vec<[[u8; 3]; SEG_FRAMES]>,
    active_frame_counts: Vec<[u16; 3]>,
    clean_frame_counts: Vec<[u16; 3]>,
    embeddings: Vec<Option<[f32; EMB_DIM]>>,
}

fn save_feature_cache(path: &Path, f: &ExtractedFeatures) {
    use std::io::Write;
    let tmp = path.with_extension("bin.tmp");
    let Ok(file) = std::fs::File::create(&tmp) else {
        return;
    };
    let mut w = std::io::BufWriter::new(file);
    let ok = (|| -> std::io::Result<()> {
        w.write_all(CACHE_MAGIC)?;
        w.write_all(&(f.total_samples as u64).to_le_bytes())?;
        w.write_all(&(f.step_samples as u64).to_le_bytes())?;
        w.write_all(&(f.num_chunks as u64).to_le_bytes())?;
        for chunk in &f.seg_binary {
            for frame in chunk {
                w.write_all(frame)?;
            }
        }
        for c in 0..f.num_chunks {
            for s in 0..3 {
                w.write_all(&f.active_frame_counts[c][s].to_le_bytes())?;
                w.write_all(&f.clean_frame_counts[c][s].to_le_bytes())?;
            }
        }
        for emb_opt in &f.embeddings {
            match emb_opt {
                None => w.write_all(&[0u8])?,
                Some(arr) => {
                    w.write_all(&[1u8])?;
                    for &v in arr {
                        w.write_all(&v.to_le_bytes())?;
                    }
                }
            }
        }
        w.flush()
    })();
    drop(w);
    if ok.is_ok() {
        let _ = std::fs::rename(&tmp, path);
    } else {
        let _ = std::fs::remove_file(&tmp);
    }
}

fn load_feature_cache(path: &Path, expected_step: usize) -> Option<ExtractedFeatures> {
    use std::io::Read;
    let data = std::fs::read(path).ok()?;
    let mut r = &data[..];
    let mut magic = [0u8; 8];
    r.read_exact(&mut magic).ok()?;
    if &magic != CACHE_MAGIC {
        return None;
    }
    let mut u64_buf = [0u8; 8];
    r.read_exact(&mut u64_buf).ok()?;
    let total_samples = u64::from_le_bytes(u64_buf) as usize;
    r.read_exact(&mut u64_buf).ok()?;
    let step_samples = u64::from_le_bytes(u64_buf) as usize;
    if step_samples != expected_step {
        return None;
    }
    r.read_exact(&mut u64_buf).ok()?;
    let num_chunks = u64::from_le_bytes(u64_buf) as usize;

    let mut seg_binary = vec![[[0u8; 3]; SEG_FRAMES]; num_chunks];
    for chunk in &mut seg_binary {
        for frame in chunk {
            r.read_exact(frame).ok()?;
        }
    }
    let mut active_frame_counts = vec![[0u16; 3]; num_chunks];
    let mut clean_frame_counts = vec![[0u16; 3]; num_chunks];
    let mut u16_buf = [0u8; 2];
    for c in 0..num_chunks {
        for s in 0..3 {
            r.read_exact(&mut u16_buf).ok()?;
            active_frame_counts[c][s] = u16::from_le_bytes(u16_buf);
            r.read_exact(&mut u16_buf).ok()?;
            clean_frame_counts[c][s] = u16::from_le_bytes(u16_buf);
        }
    }
    let mut embeddings = vec![None; num_chunks * 3];
    let mut flag = [0u8; 1];
    let mut f32_buf = [0u8; 4];
    for slot in &mut embeddings {
        r.read_exact(&mut flag).ok()?;
        if flag[0] == 1 {
            let mut arr = [0.0f32; EMB_DIM];
            for v in &mut arr {
                r.read_exact(&mut f32_buf).ok()?;
                *v = f32::from_le_bytes(f32_buf);
            }
            *slot = Some(arr);
        }
    }

    Some(ExtractedFeatures {
        total_samples,
        step_samples,
        num_chunks,
        backend_str: "cached".to_string(),
        gpu_name: detect_gpu_name(),
        seg_binary,
        active_frame_counts,
        clean_frame_counts,
        embeddings,
    })
}

fn finish_clustering_and_reconstruct<F>(
    feat: &ExtractedFeatures,
    params: &DiarizeParams,
    t0: Instant,
    mut control_cb: F,
) -> Result<DiarizationOutput, PipelineError>
where
    F: FnMut(&str, usize, usize) -> Result<(), PipelineError>,
{
    let duration_sec = (feat.total_samples as f64) / (SAMPLE_RATE as f64);
    let total_frames = feat.total_samples.saturating_sub(RF_SIZE) / RF_SHIFT + 1;
    let speech_active = frame_speech_activity(&feat.seg_binary, feat.step_samples, total_frames);
    let any_speech = speech_active.iter().any(|&a| a);

    if !any_speech {
        return Ok(DiarizationOutput {
            model: "pyannote-segmentation-3.0 + campplus_zh_en_advanced".to_string(),
            thiet_bi: feat.backend_str.clone(),
            gpu: feat.gpu_name.clone(),
            thoi_luong_giay: (duration_sec * 100.0).round() / 100.0,
            giay_xu_ly: (t0.elapsed().as_secs_f64() * 10.0).round() / 10.0,
            so_nguoi: 0,
            doan: Vec::new(),
        });
    }

    let (hard_clusters, num_clusters) = cluster_chunk_embeddings(
        feat.num_chunks,
        SEG_FRAMES,
        &feat.clean_frame_counts,
        &feat.active_frame_counts,
        &feat.embeddings,
        &params.cluster,
    );

    let k_stride = num_clusters.max(1);
    let mut activations = vec![0u16; total_frames * k_stride];

    for (c, chunk_seg) in feat.seg_binary.iter().enumerate() {
        let base_frame = chunk_frame_offset(c, feat.step_samples);
        let cl = hard_clusters[c];
        for (f, frame) in chunk_seg.iter().enumerate() {
            let gf = base_frame + f;
            if gf >= total_frames {
                break;
            }
            for s in 0..3 {
                if frame[s] == 1 && cl[s] >= 0 {
                    let k = cl[s] as usize;
                    let mut dup = false;
                    for s2 in 0..s {
                        if frame[s2] == 1 && cl[s2] == cl[s] {
                            dup = true;
                            break;
                        }
                    }
                    if !dup {
                        activations[gf * k_stride + k] += 1;
                    }
                }
            }
        }
    }

    let mut frame_speaker: Vec<i32> = vec![-1; total_frames];
    for gf in 0..total_frames {
        if !speech_active[gf] {
            continue;
        }
        let row = &activations[gf * k_stride..(gf + 1) * k_stride];
        let mut best_k = 0usize;
        let mut best_v = row[0];
        for k in 1..k_stride {
            if row[k] > best_v {
                best_v = row[k];
                best_k = k;
            }
        }
        if best_v > 0 {
            frame_speaker[gf] = best_k as i32;
        }
    }

    control_cb("discrete_diarization", 1, 1)?;

    let frame_step_sec = (RF_SHIFT as f64) / (SAMPLE_RATE as f64);
    let frame_offset_sec = (0.5 * (RF_SIZE as f64)) / (SAMPLE_RATE as f64) - 0.5 * frame_step_sec;

    let mut raw_turns: Vec<(f64, f64, i32)> = Vec::new();
    let mut cur_spk = -1i32;
    let mut cur_start_gf = 0usize;

    for (gf, &spk) in frame_speaker.iter().enumerate() {
        if spk != cur_spk {
            if cur_spk >= 0 {
                let s_sec = (frame_offset_sec + (cur_start_gf as f64) * frame_step_sec).max(0.0);
                let e_sec = (frame_offset_sec + (gf as f64) * frame_step_sec).min(duration_sec);
                if e_sec > s_sec {
                    raw_turns.push((s_sec, e_sec, cur_spk));
                }
            }
            cur_spk = spk;
            cur_start_gf = gf;
        }
    }
    if cur_spk >= 0 {
        let s_sec = (frame_offset_sec + (cur_start_gf as f64) * frame_step_sec).max(0.0);
        let e_sec = (frame_offset_sec + (total_frames as f64) * frame_step_sec).min(duration_sec);
        if e_sec > s_sec {
            raw_turns.push((s_sec, e_sec, cur_spk));
        }
    }

    let mut merged_turns: Vec<(f64, f64, i32)> = Vec::with_capacity(raw_turns.len());
    for (s, e, spk) in raw_turns {
        if let Some(last) = merged_turns.last_mut() {
            if last.2 == spk && (s - last.1) <= params.min_duration_off.max(1e-4) {
                last.1 = e;
                continue;
            }
        }
        merged_turns.push((s, e, spk));
    }
    if params.min_duration_on > 0.0 {
        merged_turns.retain(|&(s, e, _)| (e - s) >= params.min_duration_on);
    }

    let mut label_order: std::collections::HashMap<i32, usize> = std::collections::HashMap::new();
    let mut segments = Vec::with_capacity(merged_turns.len());
    for (s, e, spk) in merged_turns {
        let next_idx = label_order.len();
        let idx = *label_order.entry(spk).or_insert(next_idx);
        segments.push(TurnSegment {
            bat_dau: (s * 1000.0).round() / 1000.0,
            ket_thuc: (e * 1000.0).round() / 1000.0,
            nguoi_noi: format!("SPEAKER_{idx:02}"),
        });
    }

    let elapsed = t0.elapsed().as_secs_f64();
    Ok(DiarizationOutput {
        model: "pyannote-segmentation-3.0 + campplus_zh_en_advanced".to_string(),
        thiet_bi: feat.backend_str.clone(),
        gpu: feat.gpu_name.clone(),
        thoi_luong_giay: (duration_sec * 100.0).round() / 100.0,
        giay_xu_ly: (elapsed * 10.0).round() / 10.0,
        so_nguoi: label_order.len(),
        doan: segments,
    })
}

/// Fast path: re-cluster directly from an existing `.bin` feature cache without decoding audio or running ONNX!
pub fn recluster_from_cache_file(cache_path: &Path, params: &DiarizeParams) -> Option<Result<DiarizationOutput, PipelineError>> {
    let t0 = Instant::now();
    let step_samples = ((params.window_shift_ratio.clamp(0.05, 1.0) * (WINDOW_SAMPLES as f64)).round() as usize).max(1600);
    let feat = load_feature_cache(cache_path, step_samples)?;
    Some(finish_clustering_and_reconstruct(&feat, params, t0, |_, _, _| Ok(())))
}

/// Run full speaker diarization on 16 kHz mono float32 `samples`.
/// `control_cb(step, completed, total) -> Result<(), PipelineError>` is invoked periodically for progress + instant stop.
pub fn run_diarization_pipeline<F>(
    samples: &[f32],
    params: &DiarizeParams,
    mut control_cb: F,
) -> Result<DiarizationOutput, PipelineError>
where
    F: FnMut(&str, usize, usize) -> Result<(), PipelineError>,
{
    let t0 = Instant::now();
    let step_samples = ((params.window_shift_ratio.clamp(0.05, 1.0) * (WINDOW_SAMPLES as f64)).round() as usize).max(1600);
    if let Some(ref cp) = params.cache_path {
        if let Some(mut feat) = load_feature_cache(cp, step_samples) {
            if feat.total_samples == samples.len() {
                feat.backend_str = "cache".to_string();
                return finish_clustering_and_reconstruct(&feat, params, t0, control_cb);
            }
        }
    }
    let duration_sec = (samples.len() as f64) / (SAMPLE_RATE as f64);
    let env = get_ort_env(&params.runtime_dir)?;

    let _run_guard = RUN_LOCK.lock().unwrap_or_else(|poisoned| poisoned.into_inner());
    // Session (và bộ nhớ ORT của chúng) chỉ sống trong lần chạy này: dựng ở đây, thả ngay sau bước embedding; lỗi, dừng
    // (control_cb trả Err) hay panic giữa chừng thì cũng được thả khi hàm thoát / tháo ngăn xếp. Không giữ giữa các bài:
    // bài sau dựng lại (vài trăm ms) thay vì giữ hàng trăm MB.
    let (backend, mut seg_sessions, mut emb_sessions) = build_sessions(
        env,
        &params.seg_model,
        &params.emb_model,
        &params.device,
        params.threads,
    )?;
    let gpu_name = if backend != ActiveBackend::Cpu {
        detect_gpu_name()
    } else {
        None
    };

    if samples.len() < 1600 {
        return Ok(DiarizationOutput {
            model: "pyannote-segmentation-3.0 + campplus_zh_en_advanced".to_string(),
            thiet_bi: backend.as_str().to_string(),
            gpu: gpu_name,
            thoi_luong_giay: (duration_sec * 100.0).round() / 100.0,
            giay_xu_ly: 0.0,
            so_nguoi: 0,
            doan: Vec::new(),
        });
    }

    // -------------------------------------------------------------------------
    // 1. Batched Sliding-Window Segmentation (`[32, 1, 160000]`)
    // -------------------------------------------------------------------------
    let num_chunks = if samples.len() <= WINDOW_SAMPLES {
        1
    } else {
        1 + (samples.len() - WINDOW_SAMPLES).div_ceil(step_samples)
    };

    control_cb("segmentation", 0, num_chunks)?;

    let mut seg_binary: Vec<[[u8; 3]; SEG_FRAMES]> = vec![[[0u8; 3]; SEG_FRAMES]; num_chunks];

    if seg_sessions.len() > 1 {
        // Multi-worker parallel AVX2 CPU segmentation: process super-steps of `n_workers * 4` chunks so progress & stop stay responsive!
        let n_workers = seg_sessions.len();
        // 4 cửa sổ 10 s mỗi lần chạy của một session (trước đây 8): bộ nhớ tạm của ORT theo cỡ lô nhỏ đi, kết quả từng
        // cửa sổ không đổi.
        let per_worker_batch = 4usize;
        let super_step = n_workers * per_worker_batch;
        let mut c_base = 0usize;

        while c_base < num_chunks {
            let super_end = (c_base + super_step).min(num_chunks);
            let count = super_end - c_base;
            let worker_share = count.div_ceil(n_workers);

            let sub_results: Result<Vec<(usize, Vec<[[u8; 3]; SEG_FRAMES]>)>, String> = seg_sessions
                .par_iter_mut()
                .enumerate()
                .map(|(wi, session)| {
                    let w_start = (wi * worker_share).min(count);
                    let w_end = (w_start + worker_share).min(count);
                    if w_start >= w_end {
                        return Ok((c_base + w_start, Vec::new()));
                    }
                    let cur_b = w_end - w_start;
                    let mut local_buf = vec![0.0f32; cur_b * WINDOW_SAMPLES];
                    for bi in 0..cur_b {
                        let dst = &mut local_buf[bi * WINDOW_SAMPLES..(bi + 1) * WINDOW_SAMPLES];
                        let start = (c_base + w_start + bi) * step_samples;
                        let end = (start + WINDOW_SAMPLES).min(samples.len());
                        let copy_len = end.saturating_sub(start);
                        if copy_len > 0 {
                            dst[..copy_len].copy_from_slice(&samples[start..end]);
                        }
                    }
                    let input_tensor =
                        TensorRef::from_array_view(([cur_b, 1, WINDOW_SAMPLES], &local_buf[..]))
                            .map_err(|e| e.to_string())?;
                    let outputs = session
                        .run(ort::inputs![input_tensor])
                        .map_err(|e| format!("Lỗi chạy model segmentation: {e}"))?;
                    let (shape, logits) = outputs[0].try_extract_tensor::<f32>().map_err(|e| e.to_string())?;
                    let frames_out = (shape[1] as usize).min(SEG_FRAMES);
                    let classes_out = shape[2] as usize;

                    let mut decoded = vec![[[0u8; 3]; SEG_FRAMES]; cur_b];
                    for bi in 0..cur_b {
                        let chunk_logits = &logits[bi * (shape[1] as usize) * classes_out..];
                        for f in 0..frames_out {
                            let row = &chunk_logits[f * classes_out..(f + 1) * classes_out];
                            let mut best_cls = 0usize;
                            let mut best_val = row[0];
                            for cls in 1..classes_out.min(SEG_CLASSES) {
                                if row[cls] > best_val {
                                    best_val = row[cls];
                                    best_cls = cls;
                                }
                            }
                            decoded[bi][f] = POWERSET_MAP[best_cls];
                        }
                    }
                    Ok((c_base + w_start, decoded))
                })
                .collect();

            for (offset, decoded) in sub_results.map_err(PipelineError::Runtime)? {
                for (i, chunk_arr) in decoded.into_iter().enumerate() {
                    seg_binary[offset + i] = chunk_arr;
                }
            }
            c_base = super_end;
            control_cb("segmentation", c_base, num_chunks)?;
        }
    } else {
        let mut batch_buf = vec![0.0f32; SEG_BATCH * WINDOW_SAMPLES];
        let mut c_idx = 0usize;
        while c_idx < num_chunks {
            let cur_b = (num_chunks - c_idx).min(SEG_BATCH);
            for bi in 0..cur_b {
                let dst = &mut batch_buf[bi * WINDOW_SAMPLES..(bi + 1) * WINDOW_SAMPLES];
                let start = (c_idx + bi) * step_samples;
                let end = (start + WINDOW_SAMPLES).min(samples.len());
                let copy_len = end.saturating_sub(start);
                if copy_len > 0 {
                    dst[..copy_len].copy_from_slice(&samples[start..end]);
                }
                if copy_len < WINDOW_SAMPLES {
                    dst[copy_len..].fill(0.0);
                }
            }

            let input_tensor =
                TensorRef::from_array_view(([cur_b, 1, WINDOW_SAMPLES], &batch_buf[..cur_b * WINDOW_SAMPLES]))
                    .map_err(|e| PipelineError::Runtime(e.to_string()))?;
            let outputs = seg_sessions[0]
                .run(ort::inputs![input_tensor])
                .map_err(|e| PipelineError::Runtime(format!("Lỗi chạy model segmentation: {e}")))?;

            let (shape, logits) = outputs[0]
                .try_extract_tensor::<f32>()
                .map_err(|e| PipelineError::Runtime(e.to_string()))?;
            let frames_out = (shape[1] as usize).min(SEG_FRAMES);
            let classes_out = shape[2] as usize;

            for bi in 0..cur_b {
                let chunk_logits = &logits[bi * (shape[1] as usize) * classes_out..];
                let dst_chunk = &mut seg_binary[c_idx + bi];
                for f in 0..frames_out {
                    let row = &chunk_logits[f * classes_out..(f + 1) * classes_out];
                    let mut best_cls = 0usize;
                    let mut best_val = row[0];
                    for cls in 1..classes_out.min(SEG_CLASSES) {
                        if row[cls] > best_val {
                            best_val = row[cls];
                            best_cls = cls;
                        }
                    }
                    dst_chunk[f] = POWERSET_MAP[best_cls];
                }
            }
            drop(outputs);

            c_idx += cur_b;
            control_cb("segmentation", c_idx, num_chunks)?;
        }
    }

    // Xong segmentation: thả session của nó (cả vùng nhớ ORT đã nới trong lúc chạy) trước bước embedding.
    drop(seg_sessions);

    // -------------------------------------------------------------------------
    // 2. Frame-Level Instantaneous Speaker Counting (`speaker_count`)
    // -------------------------------------------------------------------------
    let total_frames = samples.len().saturating_sub(RF_SIZE) / RF_SHIFT + 1;
    let any_speech = frame_speech_activity(&seg_binary, step_samples, total_frames).iter().any(|&a| a);
    control_cb("speaker_counting", 1, 1)?;

    if !any_speech {
        return Ok(DiarizationOutput {
            model: "pyannote-segmentation-3.0 + campplus_zh_en_advanced".to_string(),
            thiet_bi: backend.as_str().to_string(),
            gpu: gpu_name,
            thoi_luong_giay: (duration_sec * 100.0).round() / 100.0,
            giay_xu_ly: (t0.elapsed().as_secs_f64() * 10.0).round() / 10.0,
            so_nguoi: 0,
            doan: Vec::new(),
        });
    }

    // -------------------------------------------------------------------------
    // 3. Parallel Kaldi Fbank + Batched CAM++ Speaker Embeddings
    // -------------------------------------------------------------------------
    struct FbankTask {
        slot_idx: usize, // `c * 3 + s`
        num_frames: usize,
        feats: Vec<f32>,
    }

    // Tính fbank + embedding theo lô [`slot_window_chunks`] cửa sổ thay vì cả bài một lượt: mỗi cặp (cửa sổ, người nói)
    // giữ ~320 KB fbank, bài 68 phút ~12 nghìn cặp thành vài GB (máy ảo Android 4 GB hết cả RAM lẫn swap). Mỗi cặp tính
    // độc lập nên embedding không đổi theo cỡ lô cửa sổ. Trên CPU (1 hay nhiều session) mỗi cặp chạy riêng với đúng số
    // khung của nó, không ghép lô, không đệm, nên số session không làm đổi đầu vào CAM++. DirectML / CUDA ghép lô trong
    // từng lô cửa sổ: mỗi cặp đệm lặp khung tới bucket theo độ dài của chính nó (lệch nhẹ mean/std pooling so với CPU).
    let window_chunks = slot_window_chunks();
    let total_slots = num_chunks * 3;
    let mut active_frame_counts = vec![[0u16; 3]; num_chunks];
    let mut clean_frame_counts = vec![[0u16; 3]; num_chunks];
    let mut embeddings: Vec<Option<[f32; EMB_DIM]>> = vec![None; total_slots];
    control_cb("embeddings", 0, total_slots.max(1))?;

    let mut win_start = 0usize;
    while win_start < num_chunks {
        let win_end = (win_start + window_chunks).min(num_chunks);
        // Extract waveforms + compute 80-dim Fbank across all CPU cores in parallel (một lô cửa sổ).
        let slot_meta: Vec<(u16, u16, Option<(usize, Vec<f32>)>)> = (win_start * 3..win_end * 3)
            .into_par_iter()
            .map(|slot_idx| {
                let c = slot_idx / 3;
                let s = slot_idx % 3;
                let (act, cln, wav) = extract_speaker_waveform(samples, c * step_samples, &seg_binary[c], s);
                let fbank = if wav.len() >= 400 {
                    compute_fbank_cmvn(&wav)
                } else {
                    None
                };
                (act, cln, fbank)
            })
            .collect();

        let mut tasks = Vec::new();
        for (k, (act, cln, fbank_opt)) in slot_meta.into_iter().enumerate() {
            let slot_idx = win_start * 3 + k;
            let c = slot_idx / 3;
            let s = slot_idx % 3;
            active_frame_counts[c][s] = act;
            clean_frame_counts[c][s] = cln;
            if let Some((nf, feats)) = fbank_opt {
                tasks.push(FbankTask {
                    slot_idx,
                    num_frames: nf,
                    feats,
                });
            }
        }
        let total_tasks = tasks.len();

        if !tasks.is_empty() {
            if backend == ActiveBackend::Cpu || emb_sessions.len() > 1 {
                // CPU: mỗi session chạy từng cặp `[1, num_frames, 80]` đúng độ dài (1 session thì chạy tuần tự), không
                // đệm lặp khung, nên 1 hay nhiều session cho cùng đầu vào CAM++.
                let n_workers = emb_sessions.len();
                let chunk_sz = tasks.len().div_ceil(n_workers);
                let results: Result<Vec<Vec<(usize, [f32; EMB_DIM])>>, String> = emb_sessions
                    .par_iter_mut()
                    .enumerate()
                    .map(|(wi, session)| {
                        let a = (wi * chunk_sz).min(tasks.len());
                        let b = (a + chunk_sz).min(tasks.len());
                        let mut out = Vec::with_capacity(b.saturating_sub(a));
                        for task in &tasks[a..b] {
                            let t = TensorRef::from_array_view(([1usize, task.num_frames, NUM_BINS], &task.feats[..]))
                                .map_err(|e| e.to_string())?;
                            let res = session.run(ort::inputs![t]).map_err(|e| e.to_string())?;
                            let (_, data) = res[0].try_extract_tensor::<f32>().map_err(|e| e.to_string())?;
                            let mut arr = [0.0f32; EMB_DIM];
                            arr.copy_from_slice(&data[..EMB_DIM]);
                            out.push((task.slot_idx, arr));
                        }
                        Ok(out)
                    })
                    .collect();

                for part in results.map_err(PipelineError::Runtime)? {
                    for (slot_idx, arr) in part {
                        embeddings[slot_idx] = Some(arr);
                    }
                }
            } else {
                // DirectML / CUDA (1 session GPU): ghép lô theo bucket, đệm lặp khung bằng `tile_fbank_into`.
                // Sort by frame length so batched items have nearly identical length & fixed DirectML bucket shapes!
                tasks.sort_by_key(|t| t.num_frames);
                let emb_batch = params.emb_batch_size.max(1);
                let mut batch_fbank_buf: Vec<f32> = Vec::new();
                let mut done = 0usize;

                while done < total_tasks {
                    // Group up to `emb_batch` items sharing the same bucket length
                    let first_bucket = if emb_batch == 1 {
                        tasks[done].num_frames
                    } else {
                        bucket_frame_len(tasks[done].num_frames)
                    };
                    let mut end = done + 1;
                    while end < total_tasks && (end - done) < emb_batch {
                        if bucket_frame_len(tasks[end].num_frames) != first_bucket {
                            break;
                        }
                        end += 1;
                    }
                    let cur_b = end - done;
                    let run_b = if backend == ActiveBackend::DirectML && emb_batch > 1 && cur_b < emb_batch && total_tasks >= emb_batch {
                        emb_batch
                    } else {
                        cur_b
                    };

                    let needed = run_b * first_bucket * NUM_BINS;
                    if batch_fbank_buf.len() < needed {
                        batch_fbank_buf.resize(needed, 0.0);
                    }
                    let stride = first_bucket * NUM_BINS;
                    for bi in 0..run_b {
                        let dst = &mut batch_fbank_buf[bi * stride..(bi + 1) * stride];
                        if bi < cur_b {
                            let task = &tasks[done + bi];
                            tile_fbank_into(&task.feats, task.num_frames, first_bucket, dst);
                        } else {
                            dst.fill(0.0);
                        }
                    }

                    let input_tensor =
                        TensorRef::from_array_view(([run_b, first_bucket, NUM_BINS], &batch_fbank_buf[..needed]))
                            .map_err(|e| PipelineError::Runtime(e.to_string()))?;
                    let outputs = emb_sessions[0]
                        .run(ort::inputs![input_tensor])
                        .map_err(|e| PipelineError::Runtime(format!("Lỗi chạy model embedding: {e}")))?;

                    let (_, emb_data) = outputs[0]
                        .try_extract_tensor::<f32>()
                        .map_err(|e| PipelineError::Runtime(e.to_string()))?;

                    for bi in 0..cur_b {
                        let mut arr = [0.0f32; EMB_DIM];
                        arr.copy_from_slice(&emb_data[bi * EMB_DIM..(bi + 1) * EMB_DIM]);
                        embeddings[tasks[done + bi].slot_idx] = Some(arr);
                    }
                    drop(outputs);

                    done = end;
                }
            }
        }

        control_cb("embeddings", win_end * 3, total_slots.max(1))?;
        win_start = win_end;
    }

    // Hết việc cho ONNX: thả session trước bước gom cụm.
    drop(emb_sessions);

    // -------------------------------------------------------------------------
    // 4. Save Optional Feature Cache + Clustering + Exclusive Reconstruction
    // -------------------------------------------------------------------------
    let extracted = ExtractedFeatures {
        total_samples: samples.len(),
        step_samples,
        num_chunks,
        backend_str: backend.as_str().to_string(),
        gpu_name,
        seg_binary,
        active_frame_counts,
        clean_frame_counts,
        embeddings,
    };
    if let Some(ref cp) = params.cache_path {
        save_feature_cache(cp, &extracted);
    }

    finish_clustering_and_reconstruct(&extracted, params, t0, control_cb)
}

/// Số cửa sổ (chunk 10 s) tính fbank + embedding mỗi lô; ~64 × 3 × 320 KB ≈ 60 MB fbank lúc nhiều nhất.
/// `GUZZ_DIAR_WINDOW_CHUNKS` đổi được (test so với chạy cả bài một lượt).
fn slot_window_chunks() -> usize {
    std::env::var("GUZZ_DIAR_WINDOW_CHUNKS").ok().and_then(|v| v.parse().ok()).filter(|&n: &usize| n > 0).unwrap_or(64)
}

pub fn parse_linkage(name: &str) -> LinkageMethod {
    match name.trim().to_ascii_lowercase().as_str() {
        "average" | "upgma" | "cosine" => LinkageMethod::Average,
        _ => LinkageMethod::Centroid,
    }
}

#[cfg(test)]
mod window_tests {
    use crate::diarization::{build_params, diarize_samples_core};
    use crate::dsp::read_audio::decode_file_rust;

    /// Tính embedding theo lô cửa sổ phải ra đúng kết quả như cả bài một lượt (đường CPU). Cần âm thanh thật và ONNX
    /// Runtime: GUZZ_DIAR_TEST_AUDIO, GUZZ_DIAR_RUNTIME (thư mục onnxruntime.dll), GUZZ_DIAR_SEG, GUZZ_DIAR_EMB.
    ///   cargo test --release --lib window_tests -- --ignored --nocapture
    #[test]
    #[ignore]
    fn windowed_embeddings_match_whole_file() {
        let env = |k: &str| std::env::var(k).unwrap_or_else(|_| panic!("thiếu {k}"));
        let samples = decode_file_rust(&env("GUZZ_DIAR_TEST_AUDIO"), 16_000, None).expect("giải mã được");
        let params = build_params(
            &env("GUZZ_DIAR_RUNTIME"), &env("GUZZ_DIAR_SEG"), &env("GUZZ_DIAR_EMB"), None, "cpu", 0, 0.1, 0.72, 0.20, 12,
            0, 0, 0, "centroid", true, 0.0, 0.0, 16,
        );
        let run = |w: &str| {
            // Test chạy một mình (ignored), đặt biến môi trường trước mỗi lượt.
            unsafe { std::env::set_var("GUZZ_DIAR_WINDOW_CHUNKS", w) };
            let text = diarize_samples_core(&samples, &params, &|| false, &|_, _| {}).expect("tách giọng chạy được");
            let v: serde_json::Value = serde_json::from_str(&text).unwrap();
            (v["so_nguoi"].clone(), v["doan"].clone())
        };
        let whole = run("100000000");
        let windowed = run("64");
        let n = whole.1.as_array().map(|a| a.len()).unwrap_or(0);
        println!("cả bài: {} người, {n} đoạn", whole.0);
        assert_eq!(whole, windowed);
    }
}

#[cfg(test)]
mod rounding_tests {
    use super::*;

    #[test]
    fn chunk_offset_rounds_half_to_even_like_np_rint() {
        assert_eq!(chunk_frame_offset(0, 16_000), 0);
        // 16000 / 270 = 59,26 -> 59 ; 32000 / 270 = 118,52 -> 119 (floor cũ cho 118).
        assert_eq!(chunk_frame_offset(1, 16_000), 59);
        assert_eq!(chunk_frame_offset(2, 16_000), 119);
        // Đúng nửa: 0,5 -> 0 ; 1,5 -> 2 ; 2,5 -> 2.
        assert_eq!(chunk_frame_offset(1, 135), 0);
        assert_eq!(chunk_frame_offset(3, 135), 2);
        assert_eq!(chunk_frame_offset(5, 135), 2);
        assert_eq!(chunk_frame_offset(2, 135), 1);
    }

    #[test]
    fn half_average_count_is_silence() {
        assert!(!frame_has_speech(0, 0));
        assert!(!frame_has_speech(0, 3));
        assert!(!frame_has_speech(1, 2)); // 0,5 -> rint 0
        assert!(!frame_has_speech(2, 4));
        assert!(frame_has_speech(2, 3)); // 0,67
        assert!(frame_has_speech(3, 2)); // 1,5 -> 2
        assert!(frame_has_speech(1, 1));
    }

    #[test]
    fn speech_activity_uses_rint_offset_and_half_is_silence() {
        let step = 16_000;
        let total_frames = 700;
        let mut seg = vec![[[0u8; 3]; SEG_FRAMES]; 3];
        // Khung toàn cục 100: cửa sổ 0 (khung 100) có 1 người, cửa sổ 1 (khung 41) im -> trung bình 0,5 -> im lặng.
        seg[0][100] = [1, 0, 0];
        // Khung 0 của cửa sổ 2 có 2 người: rint(118,52) = 119 -> khung toàn cục 119 có 2/3 > 0,5 -> có người nói.
        seg[2][0] = [1, 1, 0];
        let act = frame_speech_activity(&seg, step, total_frames);
        assert_eq!(act.len(), total_frames);
        assert!(!act[100], "trung bình 0,5 phải là im lặng");
        assert!(act[119], "cửa sổ 2 bắt đầu ở khung rint(c*step/RF_SHIFT)");
        assert!(!act[118], "không phải floor(c*step/RF_SHIFT)");
        assert_eq!(act.iter().filter(|&&a| a).count(), 1);
    }

    #[test]
    fn cpu_pool_shape_follows_thread_count() {
        assert_eq!(cpu_pool_shape(4), (1, 4));
        assert_eq!(cpu_pool_shape(8), (2, 4));
        assert_eq!(cpu_pool_shape(32), (4, 8));
    }
}
