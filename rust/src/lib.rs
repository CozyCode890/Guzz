//! Unified native Rust engine for Guzz (`guzz_native`):
//! - Multi-threaded audio decoding & resampling (`read_audio`)
//! - Audio cleaning DSP (`bandpass_filter`, `reduce_noise`, `suppress_transients`, `level_loudness`, `boost_and_normalize`, `trim_silence`)
//! - Silence-aware chunk splitting (`find_split_points`)
//! - Hardware-accelerated ONNX speaker diarization (`diarize_samples`, `diarize_file`, `check_diarization_env`)
//!
//! `dsp` và `diarization` là lõi thuần Rust, chép nguyên từ bản Android (GuzzMobile, `native/guzz-native`); lớp Python
//! nằm riêng ở `py_api` (bên Android là `jni_api`).

pub mod diarization;
pub mod dsp;
mod py_api;

use pyo3::prelude::*;

#[pymodule]
fn guzz_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Audio I/O + DSP + Chunker
    m.add_function(wrap_pyfunction!(py_api::read_audio, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::bandpass_filter, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::boost_and_normalize, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::level_loudness, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::reduce_noise, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::suppress_transients, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::trim_silence, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::find_split_points, m)?)?;

    // Native ONNX Speaker Diarization
    m.add_function(wrap_pyfunction!(py_api::diarize_samples, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::diarize_file, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::check_diarization_env, m)?)?;
    m.add_function(wrap_pyfunction!(py_api::extract_embedding, m)?)?;
    Ok(())
}
