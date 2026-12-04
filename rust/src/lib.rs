//! Unified native Rust engine for Guzz (`guzz_native`):
//! - Multi-threaded audio decoding & resampling (`read_audio`)
//! - Audio cleaning DSP (`bandpass_filter`, `reduce_noise`, `suppress_transients`, `level_loudness`, `boost_and_normalize`, `trim_silence`)
//! - Silence-aware chunk splitting (`find_split_points`)
//! - Hardware-accelerated ONNX speaker diarization (`diarize_samples`, `diarize_file`, `check_diarization_env`)

mod diarization;
mod dsp;

use pyo3::prelude::*;

#[pymodule]
fn guzz_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    // Audio I/O + DSP + Chunker
    m.add_function(wrap_pyfunction!(dsp::read_audio::read_audio, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::bandpass_filter::bandpass_filter, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::boost_and_normalize::boost_and_normalize, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::level_loudness::level_loudness, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::reduce_noise::reduce_noise, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::suppress_transients::suppress_transients, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::trim_silence::trim_silence, m)?)?;
    m.add_function(wrap_pyfunction!(dsp::find_split_points::find_split_points, m)?)?;

    // Native ONNX Speaker Diarization
    m.add_function(wrap_pyfunction!(diarization::diarize_samples, m)?)?;
    m.add_function(wrap_pyfunction!(diarization::diarize_file, m)?)?;
    m.add_function(wrap_pyfunction!(diarization::check_diarization_env, m)?)?;
    m.add_function(wrap_pyfunction!(diarization::extract_embedding, m)?)?;
    Ok(())
}
