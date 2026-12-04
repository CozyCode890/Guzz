pub mod clustering;
pub mod fbank;
pub mod pipeline;

use crate::diarization::clustering::ClusterConfig;
use crate::diarization::pipeline::{
    DiarizeParams, PipelineError, check_environment as run_env_check, parse_linkage, run_diarization_pipeline,
};
use std::path::PathBuf;

pub fn step_bounds(step: &str) -> (f64, f64) {
    match step {
        "segmentation" => (0.0, 0.30),
        "speaker_counting" => (0.30, 0.32),
        "embeddings" => (0.32, 0.95),
        "discrete_diarization" => (0.95, 1.0),
        _ => (0.0, 1.0),
    }
}

#[allow(clippy::too_many_arguments)]
pub fn build_params(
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

/// Tách giọng trên mảng 16 kHz mono float32 (bản lõi của `diarize_samples`): trả JSON cùng định dạng
/// `diarization_worker.py`. [should_stop] được hỏi ở mỗi lần báo tiến độ; [on_progress] nhận (tỉ lệ 0–1, tên bước).
pub fn diarize_samples_core(
    samples: &[f32],
    params: &DiarizeParams,
    should_stop: &dyn Fn() -> bool,
    on_progress: &dyn Fn(f64, &str),
) -> Result<String, PipelineError> {
    let out = run_diarization_pipeline(samples, params, |step, done, total| {
        if should_stop() {
            return Err(PipelineError::Stopped);
        }
        let (head, tail) = step_bounds(step);
        let frac = head + (tail - head) * ((done as f64) / (total.max(1) as f64));
        on_progress(frac, step);
        Ok(())
    })?;
    serde_json::to_string(&out).map_err(|e| PipelineError::Runtime(e.to_string()))
}

/// Kiểm thư viện ONNX Runtime, model và thiết bị chạy; trả JSON.
pub fn check_diarization_env_core(params: &DiarizeParams) -> Result<String, PipelineError> {
    let info = run_env_check(params)?;
    serde_json::to_string(&info).map_err(|e| PipelineError::Runtime(e.to_string()))
}
