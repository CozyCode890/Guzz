//! Lớp Python (pyo3) của `guzz_native`, đối xứng với `jni_api.rs` của bản Android: mỗi `#[pyfunction]` chỉ đổi
//! mảng NumPy <-> `Vec` / slice rồi gọi hàm lõi thuần Rust (`*_core` trong `dsp`, `diarization`); phần tính nặng chạy
//! trong `py.detach` (nhả GIL) như bản cũ. Tên hàm, tham số, mặc định, loại lỗi Python và hình dạng kết quả giữ như
//! bản cũ; riêng `reduce_noise` trả float32 (bản cũ float64, giá trị như nhau sau `np.ascontiguousarray(y, float32)`).
//! Các hàm nhận mảng mẫu chỉ nhận mảng 1 chiều (mono), mảng nhiều chiều ném `ValueError` (xem [require_1d]).

use crate::diarization::pipeline::{self, DiarizeParams, PipelineError, recluster_from_cache_file};
use crate::diarization::{build_params, check_diarization_env_core, diarize_samples_core, fbank};
use crate::dsp::bandpass_filter::bandpass_filter_core;
use crate::dsp::boost_and_normalize::boost_and_normalize_core;
use crate::dsp::find_split_points::find_split_points_core;
use crate::dsp::level_loudness::level_loudness_core;
use crate::dsp::read_audio::decode_file_rust;
use crate::dsp::reduce_noise::reduce_noise_core;
use crate::dsp::suppress_transients::suppress_transients_core;
use crate::dsp::trim_silence::trim_silence_core;
use numpy::ndarray::{Array1, ArrayD, IxDyn};
use numpy::{IntoPyArray, PyArray1, PyArrayDyn, PyArrayMethods, PyReadonlyArrayDyn};
use pyo3::exceptions::{PyInterruptedError, PyOverflowError, PyRuntimeError, PyValueError, PyZeroDivisionError};
use pyo3::prelude::*;
use std::borrow::Cow;
use std::path::PathBuf;

// ---------------------------------------------------------------- tiện ích chung

/// Lỗi (chuỗi) của hàm lõi DSP -> đúng loại ngoại lệ Python mà bản cũ ném (cùng thông điệp với bản Python gốc).
fn dsp_err(msg: String) -> PyErr {
    match msg.as_str() {
        "cannot convert float infinity to integer" | "cannot convert float to i64" | "(34, 'Result too large')" => {
            PyOverflowError::new_err(msg)
        }
        "float division by zero" | "division by zero" => PyZeroDivisionError::new_err(msg),
        _ => PyValueError::new_err(msg),
    }
}

/// Các hàm DSP / tách người nói chỉ nhận mảng mono 1 chiều: mảng nhiều chiều mà làm phẳng thì sẽ trộn các kênh vào
/// nhau, nên ném `ValueError` thay cho làm phẳng âm thầm. Mảng 1 chiều không liền mạch (có stride) vẫn nhận.
fn require_1d(y: &PyReadonlyArrayDyn<'_, f32>, func: &str) -> PyResult<()> {
    let ndim = y.as_array().ndim();
    if ndim != 1 {
        return Err(PyValueError::new_err(format!(
            "{func}: cần mảng mono 1 chiều, nhận mảng {ndim} chiều (shape {:?})",
            y.as_array().shape()
        )));
    }
    Ok(())
}

/// Mẫu của mảng đầu vào, mượn thẳng khi liền mạch, không thì chép theo thứ tự logic (như bản cũ).
fn borrow_samples<'a>(y: &'a PyReadonlyArrayDyn<'_, f32>) -> Cow<'a, [f32]> {
    match y.as_slice() {
        Ok(s) => Cow::Borrowed(s),
        Err(_) => Cow::Owned(y.as_array().iter().copied().collect()),
    }
}

/// Bản sao phẳng của mảng đầu vào (để hàm lõi sửa tại chỗ) cùng hình dạng của nó.
fn copy_samples(y: &PyReadonlyArrayDyn<'_, f32>) -> (Vec<f32>, Vec<usize>) {
    (borrow_samples(y).into_owned(), y.as_array().shape().to_vec())
}

/// [out] giống từng bit mảng đầu vào [y] (cùng thứ tự phẳng như [borrow_samples]).
fn same_bits(y: &PyReadonlyArrayDyn<'_, f32>, out: &[f32]) -> bool {
    let eq = |a: &f32, b: &f32| a.to_bits() == b.to_bits();
    match y.as_slice() {
        Ok(s) => s.len() == out.len() && s.iter().zip(out).all(|(a, b)| eq(a, b)),
        Err(_) => {
            let arr = y.as_array();
            arr.len() == out.len() && arr.iter().zip(out).all(|(a, b)| eq(a, b))
        }
    }
}

/// `Vec` -> mảng NumPy hình dạng [shape] (chuyển quyền sở hữu, không chép).
fn to_pyarray(py: Python<'_>, data: Vec<f32>, shape: &[usize]) -> PyResult<Py<PyArrayDyn<f32>>> {
    let arr = ArrayD::from_shape_vec(IxDyn(shape), data).map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray(py).unbind())
}

// ---------------------------------------------------------------- đọc âm thanh + DSP + cắt đoạn

/// Giải mã + resample về mono float32 bằng Rust; `None` khi không hỗ trợ (Python dùng ffmpeg).
#[pyfunction]
#[pyo3(signature = (path, sr = 16000, track = None))]
pub(crate) fn read_audio<'py>(
    py: Python<'py>,
    path: &str,
    sr: i64,
    track: Option<i64>,
) -> PyResult<Option<Py<PyArray1<f32>>>> {
    if sr <= 0 {
        return Ok(None);
    }
    let track_idx = match track {
        None => None,
        Some(t) if t >= 0 => Some(t as usize),
        Some(_) => return Ok(None),
    };
    let path_owned = path.to_string();
    let samples = py.detach(|| decode_file_rust(&path_owned, sr as u32, track_idx));
    Ok(samples.map(|v| Array1::from(v).into_pyarray(py).unbind()))
}

#[pyfunction]
#[pyo3(signature = (y, sr, low = 80, high = 8000, order = 5))]
pub(crate) fn bandpass_filter<'py>(
    py: Python<'py>,
    y: PyReadonlyArrayDyn<'py, f32>,
    sr: i64,
    low: i64,
    high: i64,
    order: i64,
) -> PyResult<Py<PyArrayDyn<f32>>> {
    require_1d(&y, "bandpass_filter")?;
    let (mut out, shape) = copy_samples(&y);
    py.detach(|| bandpass_filter_core(&mut out, sr, low, high, order))
        .map_err(dsp_err)?;
    to_pyarray(py, out, &shape)
}

#[pyfunction]
#[pyo3(signature = (y, target_dBFS = -16.0))]
#[allow(non_snake_case)]
pub(crate) fn boost_and_normalize<'py>(
    py: Python<'py>,
    y: &Bound<'py, PyArrayDyn<f32>>,
    target_dBFS: f64,
) -> PyResult<Py<PyArrayDyn<f32>>> {
    let ro = y.readonly();
    if ro.as_array().is_empty() {
        return Ok(y.clone().unbind());
    }
    let (mut out, shape) = copy_samples(&ro);
    py.detach(|| boost_and_normalize_core(&mut out, target_dBFS))
        .map_err(dsp_err)?;
    // Hàm lõi bỏ qua (dBFS = -inf: im lặng tuyệt đối hoặc có NaN) thì bản cũ trả lại chính mảng đầu vào; còn đã
    // nhân hệ số thì luôn là mảng mới, kể cả khi hệ số đúng bằng 1. `same_bits` dừng ngay ở mẫu đầu tiên bị đổi.
    if same_bits(&ro, &out) && (out.iter().any(|v| v.is_nan()) || out.iter().all(|&v| v == 0.0)) {
        return Ok(y.clone().unbind());
    }
    to_pyarray(py, out, &shape)
}

#[pyfunction]
#[pyo3(signature = (y, sr, window_sec = Some(3.0)))]
pub(crate) fn level_loudness<'py>(
    py: Python<'py>,
    y: &Bound<'py, PyArrayDyn<f32>>,
    sr: i64,
    window_sec: Option<f64>,
) -> PyResult<Py<PyArrayDyn<f32>>> {
    // Các đường hàm lõi bỏ qua thì bản cũ trả lại chính mảng đầu vào: tắt (window_sec None / <= 0), quá ngắn (< 4 khối
    // 50 ms như LEVEL_BLOCK_MS của hàm lõi), không khối nào "có tiếng" (đường bao NaN / vô cực). Đã nhân hệ số thì luôn
    // là mảng mới, kể cả khi ra đúng như cũ (im lặng tuyệt đối, mức to đều).
    let ro = y.readonly();
    require_1d(&ro, "level_loudness")?;
    if window_sec.is_none_or(|ws| ws <= 0.0) {
        return Ok(y.clone().unbind());
    }
    let (mut out, shape) = copy_samples(&ro);
    py.detach(|| level_loudness_core(&mut out, sr, window_sec))
        .map_err(dsp_err)?;
    if same_bits(&ro, &out) {
        let block = (((sr as f64) * 50.0 / 1000.0).trunc() as i64).max(1) as usize;
        if out.len() / block < 4 || out.iter().any(|v| !v.is_finite()) {
            return Ok(y.clone().unbind());
        }
    }
    to_pyarray(py, out, &shape)
}

/// Nhận cả mảng 2-D (kênh × mẫu) như noisereduce của bản Python: khử ồn từng kênh bằng hàm lõi (mono).
#[pyfunction]
#[pyo3(signature = (y, sr, noise_sample_sec = 2.0, prop_decrease = 0.85))]
pub(crate) fn reduce_noise<'py>(
    py: Python<'py>,
    y: PyReadonlyArrayDyn<'py, f32>,
    sr: i64,
    noise_sample_sec: f64,
    prop_decrease: f64,
) -> PyResult<Py<PyArrayDyn<f32>>> {
    let arr = y.as_array();
    match arr.ndim() {
        1 => {
            let samples = borrow_samples(&y);
            let out = py
                .detach(|| reduce_noise_core(&samples, sr, noise_sample_sec, prop_decrease))
                .map_err(dsp_err)?;
            Ok(Array1::from(out).into_dyn().into_pyarray(py).unbind())
        }
        2 => {
            let (n_ch, n_fr) = (arr.shape()[0], arr.shape()[1]);
            let channels: Vec<Vec<f32>> = (0..n_ch)
                .map(|ci| (0..n_fr).map(|fi| arr[[ci, fi]]).collect())
                .collect();
            let flat = py
                .detach(|| -> Result<Vec<f32>, String> {
                    if channels.is_empty() {
                        // Không có kênh nào: vẫn kiểm tham số như bản cũ.
                        reduce_noise_core(&[], sr, noise_sample_sec, prop_decrease)?;
                    }
                    let mut flat = Vec::with_capacity(n_ch * n_fr);
                    for ch in &channels {
                        flat.extend_from_slice(&reduce_noise_core(ch, sr, noise_sample_sec, prop_decrease)?);
                    }
                    Ok(flat)
                })
                .map_err(dsp_err)?;
            to_pyarray(py, flat, &[n_ch, n_fr])
        }
        _ => Err(PyValueError::new_err("Waveform must be in shape (# frames, # channels)")),
    }
}

#[pyfunction]
#[pyo3(signature = (y, sr, threshold_db = Some(15.0)))]
pub(crate) fn suppress_transients<'py>(
    py: Python<'py>,
    y: &Bound<'py, PyArrayDyn<f32>>,
    sr: i64,
    threshold_db: Option<f64>,
) -> PyResult<(Py<PyArrayDyn<f32>>, Vec<(f64, f64, f64, f64)>)> {
    let ro = y.readonly();
    require_1d(&ro, "suppress_transients")?;
    let (mut out, shape) = copy_samples(&ro);
    drop(ro);
    let regions = py
        .detach(|| suppress_transients_core(&mut out, sr, threshold_db))
        .map_err(dsp_err)?;
    // Không ghìm vùng nào (tắt, quá ngắn, không có tiếng động vượt ngưỡng) thì hàm lõi để nguyên mẫu: bản cũ trả lại
    // chính mảng đầu vào.
    if regions.is_empty() {
        return Ok((y.clone().unbind(), regions));
    }
    Ok((to_pyarray(py, out, &shape)?, regions))
}

#[pyfunction]
#[pyo3(signature = (y, sr, silence_thresh_offset = 16.0, min_silence_len = 700, keep_silence = 300))]
pub(crate) fn trim_silence<'py>(
    py: Python<'py>,
    y: &Bound<'py, PyArrayDyn<f32>>,
    sr: i64,
    silence_thresh_offset: f64,
    min_silence_len: i64,
    keep_silence: i64,
) -> PyResult<(Py<PyArrayDyn<f32>>, Vec<Vec<i64>>)> {
    let ro = y.readonly();
    require_1d(&ro, "trim_silence")?;
    let (mut samples, _) = copy_samples(&ro);
    drop(ro);
    let n = samples.len() as i64;
    let kept = py
        .detach(|| trim_silence_core(&mut samples, sr, silence_thresh_offset, min_silence_len, keep_silence))
        .map_err(dsp_err)?;
    // Không cắt gì (hàm lõi trả [[0, len]] và để nguyên mẫu): bản cũ trả lại chính mảng đầu vào.
    if kept.len() == 1 && kept[0] == [0, n] {
        return Ok((y.clone().unbind(), kept));
    }
    Ok((Array1::from(samples).into_dyn().into_pyarray(py).unbind(), kept))
}

#[pyfunction]
#[pyo3(signature = (y, sr, chunk_minutes = 10.0, search_seconds = 20.0, min_last_chunk_seconds = 60.0))]
pub(crate) fn find_split_points(
    py: Python<'_>,
    y: PyReadonlyArrayDyn<'_, f32>,
    sr: i64,
    chunk_minutes: f64,
    search_seconds: f64,
    min_last_chunk_seconds: f64,
) -> PyResult<Vec<i64>> {
    require_1d(&y, "find_split_points")?;
    let samples = borrow_samples(&y);
    py.detach(|| find_split_points_core(&samples, sr, chunk_minutes, search_seconds, min_last_chunk_seconds))
        .map_err(dsp_err)
}

// ---------------------------------------------------------------- tách người nói (ONNX)

fn map_pipeline_err(err: PipelineError) -> PyErr {
    match err {
        PipelineError::Stopped => PyInterruptedError::new_err("STOPPED"),
        PipelineError::Env(msg) => PyRuntimeError::new_err(format!("ENV_ERROR|{msg}")),
        PipelineError::Runtime(msg) => PyRuntimeError::new_err(msg),
    }
}

/// Hỏi `should_stop()` của Python (lỗi coi như không dừng); không có hàm thì không cần GIL.
fn py_should_stop(should_stop: &Option<Py<PyAny>>) -> bool {
    let Some(stop_fn) = should_stop else {
        return false;
    };
    Python::attach(|py| stop_fn.bind(py).call0().and_then(|v| v.is_truthy()).unwrap_or(false))
}

/// Gọi `on_progress(tỉ lệ 0–1, tên bước)` của Python (bỏ qua lỗi); không có hàm thì không cần GIL.
fn py_on_progress(on_progress: &Option<Py<PyAny>>, frac: f64, step: &str) {
    if let Some(prog_fn) = on_progress {
        Python::attach(|py| {
            let _ = prog_fn.bind(py).call1((frac, step));
        });
    }
}

/// Zero-copy diarization directly on a 16 kHz mono float32 NumPy array.
/// Returns JSON string matching `diarization_worker.py` output schema.
#[pyfunction]
#[pyo3(signature = (
    samples,
    runtime_dir,
    seg_model,
    emb_model,
    device = "auto",
    threads = 0,
    window_shift_ratio = 0.1,
    threshold = 0.72,
    min_active_ratio = 0.20,
    min_cluster_size = 12,
    num_speakers = 0,
    min_speakers = 0,
    max_speakers = 0,
    linkage = "centroid",
    constrained_assignment = true,
    min_duration_on = 0.0,
    min_duration_off = 0.0,
    emb_batch_size = 16,
    cache_path = None,
    should_stop = None,
    on_progress = None,
))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn diarize_samples(
    py: Python<'_>,
    samples: PyReadonlyArrayDyn<'_, f32>,
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
    device: &str,
    threads: usize,
    window_shift_ratio: f64,
    threshold: f32,
    min_active_ratio: f32,
    min_cluster_size: usize,
    num_speakers: usize,
    min_speakers: usize,
    max_speakers: usize,
    linkage: &str,
    constrained_assignment: bool,
    min_duration_on: f64,
    min_duration_off: f64,
    emb_batch_size: usize,
    cache_path: Option<&str>,
    should_stop: Option<Py<PyAny>>,
    on_progress: Option<Py<PyAny>>,
) -> PyResult<String> {
    require_1d(&samples, "diarize_samples")?;
    let audio = borrow_samples(&samples);
    let params = build_params(
        runtime_dir,
        seg_model,
        emb_model,
        cache_path,
        device,
        threads,
        window_shift_ratio,
        threshold,
        min_active_ratio,
        min_cluster_size,
        num_speakers,
        min_speakers,
        max_speakers,
        linkage,
        constrained_assignment,
        min_duration_on,
        min_duration_off,
        emb_batch_size,
    );
    py.detach(|| {
        diarize_samples_core(
            &audio,
            &params,
            &|| py_should_stop(&should_stop),
            &|frac, step| py_on_progress(&on_progress, frac, step),
        )
    })
    .map_err(map_pipeline_err)
}

/// Diarize an audio file (`flac`, `wav`, `m4a`, `mp3`, ...) decoded to 16 kHz mono directly in Rust.
#[pyfunction]
#[pyo3(signature = (
    audio_path,
    runtime_dir,
    seg_model,
    emb_model,
    track = None,
    device = "auto",
    threads = 0,
    window_shift_ratio = 0.1,
    threshold = 0.72,
    min_active_ratio = 0.20,
    min_cluster_size = 12,
    num_speakers = 0,
    min_speakers = 0,
    max_speakers = 0,
    linkage = "centroid",
    constrained_assignment = true,
    min_duration_on = 0.0,
    min_duration_off = 0.0,
    emb_batch_size = 16,
    cache_path = None,
    should_stop = None,
    on_progress = None,
))]
#[allow(clippy::too_many_arguments)]
pub(crate) fn diarize_file(
    py: Python<'_>,
    audio_path: &str,
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
    track: Option<usize>,
    device: &str,
    threads: usize,
    window_shift_ratio: f64,
    threshold: f32,
    min_active_ratio: f32,
    min_cluster_size: usize,
    num_speakers: usize,
    min_speakers: usize,
    max_speakers: usize,
    linkage: &str,
    constrained_assignment: bool,
    min_duration_on: f64,
    min_duration_off: f64,
    emb_batch_size: usize,
    cache_path: Option<&str>,
    should_stop: Option<Py<PyAny>>,
    on_progress: Option<Py<PyAny>>,
) -> PyResult<String> {
    let path_owned = audio_path.to_string();
    let params = build_params(
        runtime_dir,
        seg_model,
        emb_model,
        cache_path,
        device,
        threads,
        window_shift_ratio,
        threshold,
        min_active_ratio,
        min_cluster_size,
        num_speakers,
        min_speakers,
        max_speakers,
        linkage,
        constrained_assignment,
        min_duration_on,
        min_duration_off,
        emb_batch_size,
    );
    py.detach(|| -> Result<String, PipelineError> {
        // Có bộ nhớ đệm đặc trưng: phân cụm lại ngay, không giải mã, không chạy ONNX.
        if let Some(ref cp) = params.cache_path {
            if let Some(cached_res) = recluster_from_cache_file(cp, &params) {
                return serde_json::to_string(&cached_res?).map_err(|e| PipelineError::Runtime(e.to_string()));
            }
        }
        let samples = decode_file_rust(&path_owned, 16_000, track)
            .ok_or_else(|| PipelineError::Runtime(format!("Không giải mã được tệp âm thanh: {path_owned}")))?;
        diarize_samples_core(
            &samples,
            &params,
            &|| py_should_stop(&should_stop),
            &|frac, step| py_on_progress(&on_progress, frac, step),
        )
    })
    .map_err(map_pipeline_err)
}

/// Check ONNX Runtime DLL, models, and GPU/CPU execution provider availability.
#[pyfunction]
#[pyo3(signature = (runtime_dir, seg_model, emb_model, device = "auto", threads = 0))]
pub(crate) fn check_diarization_env(
    py: Python<'_>,
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
    device: &str,
    threads: usize,
) -> PyResult<String> {
    let params = DiarizeParams {
        runtime_dir: PathBuf::from(runtime_dir),
        seg_model: PathBuf::from(seg_model),
        emb_model: PathBuf::from(emb_model),
        device: device.to_string(),
        threads,
        ..Default::default()
    };
    py.detach(|| check_diarization_env_core(&params))
        .map_err(map_pipeline_err)
}

/// Extract a single 192-dim speaker embedding for verification against `sherpa-onnx` golden vectors.
#[pyfunction]
pub(crate) fn extract_embedding(
    py: Python<'_>,
    samples: PyReadonlyArrayDyn<'_, f32>,
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
) -> PyResult<(Vec<f32>, Vec<f32>)> {
    let audio = borrow_samples(&samples);
    let rdir = PathBuf::from(runtime_dir);
    let _smod = PathBuf::from(seg_model);
    let emod = PathBuf::from(emb_model);

    py.detach(|| {
        let (nf, feats) = fbank::compute_fbank_cmvn(&audio)
            .ok_or_else(|| PyRuntimeError::new_err("Đoạn âm thanh quá ngắn (< 25 ms)"))?;
        let ort_env = pipeline::get_ort_env(&rdir).map_err(map_pipeline_err)?;
        let mut session = ort::session::Session::builder(ort_env)
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))?
            .commit_from_file(&emod)
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))?;
        let t = ort::value::TensorRef::from_array_view(([1usize, nf, fbank::NUM_BINS], &feats[..]))
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))?;
        let outs = session
            .run(ort::inputs![t])
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))?;
        let (_, data) = outs[0]
            .try_extract_tensor::<f32>()
            .map_err(|e| PyRuntimeError::new_err(e.to_string()))?;
        Ok((feats[..4].to_vec(), data.to_vec()))
    })
}
