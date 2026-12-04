pub mod clustering;
pub mod fbank;
pub mod pipeline;

use crate::diarization::clustering::ClusterConfig;
use crate::diarization::pipeline::{
    DiarizeParams, PipelineError, check_environment as run_env_check, parse_linkage, recluster_from_cache_file,
    run_diarization_pipeline,
};
use pyo3::exceptions::{PyInterruptedError, PyRuntimeError};
use pyo3::prelude::*;
use std::path::PathBuf;

fn step_bounds(step: &str) -> (f64, f64) {
    match step {
        "segmentation" => (0.0, 0.30),
        "speaker_counting" => (0.30, 0.32),
        "embeddings" => (0.32, 0.95),
        "discrete_diarization" => (0.95, 1.0),
        _ => (0.0, 1.0),
    }
}

#[allow(clippy::too_many_arguments)]
fn build_params(
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
    cache_path: Option<&str>,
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
) -> DiarizeParams {
    DiarizeParams {
        runtime_dir: PathBuf::from(runtime_dir),
        seg_model: PathBuf::from(seg_model),
        emb_model: PathBuf::from(emb_model),
        cache_path: cache_path.filter(|s| !s.is_empty()).map(PathBuf::from),
        device: device.to_string(),
        threads,
        window_shift_ratio,
        min_duration_on,
        min_duration_off,
        emb_batch_size,
        cluster: ClusterConfig {
            threshold,
            min_active_ratio,
            min_cluster_size,
            num_speakers,
            min_speakers,
            max_speakers,
            linkage: parse_linkage(linkage),
            constrained_assignment,
        },
    }
}

fn map_pipeline_err(err: PipelineError) -> PyErr {
    match err {
        PipelineError::Stopped => PyInterruptedError::new_err("STOPPED"),
        PipelineError::Env(msg) => PyRuntimeError::new_err(format!("ENV_ERROR|{msg}")),
        PipelineError::Runtime(msg) => PyRuntimeError::new_err(msg),
    }
}

fn invoke_python_callbacks(
    should_stop: &Option<Py<PyAny>>,
    on_progress: &Option<Py<PyAny>>,
    step: &str,
    done: usize,
    total: usize,
) -> Result<(), PipelineError> {
    if should_stop.is_none() && on_progress.is_none() {
        return Ok(());
    }
    Python::attach(|py| {
        if let Some(stop_fn) = should_stop {
            let stopped: bool = stop_fn
                .bind(py)
                .call0()
                .and_then(|v| v.is_truthy())
                .unwrap_or(false);
            if stopped {
                return Err(PipelineError::Stopped);
            }
        }
        if let Some(prog_fn) = on_progress {
            let (head, tail) = step_bounds(step);
            let frac = head + (tail - head) * ((done as f64) / (total.max(1) as f64));
            let _ = prog_fn.bind(py).call1((frac, step));
        }
        Ok(())
    })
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
    samples: numpy::PyReadonlyArrayDyn<'_, f32>,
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
    let arr = samples.as_array();
    let slice_cow: std::borrow::Cow<'_, [f32]> = match samples.as_slice() {
        Ok(s) => std::borrow::Cow::Borrowed(s),
        Err(_) => std::borrow::Cow::Owned(arr.iter().copied().collect()),
    };
    let audio: &[f32] = &slice_cow;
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

    let out = py
        .detach(|| {
            run_diarization_pipeline(audio, &params, |step, done, total| {
                invoke_python_callbacks(&should_stop, &on_progress, step, done, total)
            })
        })
        .map_err(map_pipeline_err)?;

    serde_json::to_string(&out).map_err(|e| PyRuntimeError::new_err(e.to_string()))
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

    let out = py
        .detach(|| -> Result<pipeline::DiarizationOutput, PipelineError> {
            if let Some(ref cp) = params.cache_path {
                if let Some(cached_res) = recluster_from_cache_file(cp, &params) {
                    return cached_res;
                }
            }
            let samples = crate::dsp::read_audio::decode_file_rust(&path_owned, 16_000, track)
                .ok_or_else(|| PipelineError::Runtime(format!("Không giải mã được tệp âm thanh: {path_owned}")))?;
            run_diarization_pipeline(&samples, &params, |step, done, total| {
                invoke_python_callbacks(&should_stop, &on_progress, step, done, total)
            })
        })
        .map_err(map_pipeline_err)?;

    serde_json::to_string(&out).map_err(|e| PyRuntimeError::new_err(e.to_string()))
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
    let info = py.detach(|| run_env_check(&params)).map_err(map_pipeline_err)?;
    serde_json::to_string(&info).map_err(|e| PyRuntimeError::new_err(e.to_string()))
}

/// Extract a single 192-dim speaker embedding for verification against `sherpa-onnx` golden vectors.
#[pyfunction]
pub(crate) fn extract_embedding(
    py: Python<'_>,
    samples: numpy::PyReadonlyArrayDyn<'_, f32>,
    runtime_dir: &str,
    seg_model: &str,
    emb_model: &str,
) -> PyResult<(Vec<f32>, Vec<f32>)> {
    let arr = samples.as_array();
    let slice_cow: std::borrow::Cow<'_, [f32]> = match samples.as_slice() {
        Ok(s) => std::borrow::Cow::Borrowed(s),
        Err(_) => std::borrow::Cow::Owned(arr.iter().copied().collect()),
    };
    let audio: &[f32] = &slice_cow;
    let rdir = PathBuf::from(runtime_dir);
    let _smod = PathBuf::from(seg_model);
    let emod = PathBuf::from(emb_model);

    py.detach(|| {
        let (nf, feats) = fbank::compute_fbank_cmvn(audio)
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
