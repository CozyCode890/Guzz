//! Kaldi-compatible 80-dim Mel-Filterbank feature extractor for 3D-Speaker CAM++.
//! Matches `sherpa_onnx.FeatureExtractorConfig` (`kaldi-native-fbank`) bit-for-bit:
//!   - sample_rate = 16000, normalize_samples = true (samples in [-1, 1])
//!   - frame_length = 25 ms (400 samples), frame_shift = 10 ms (160 samples), snip_edges = false
//!   - remove_dc_offset = true, preemph_coeff = 0.97, window = "povey", dither = 0.0
//!   - fft_size = 512, num_mel_bins = 80, low_freq = 20 Hz, high_freq = -400 Hz (7600 Hz)
//!   - use_power = true, use_log_fbank = true, htk_compat = false
//!   - feature_normalize_type = "global-mean" (utterance-level CMVN subtract mean)

use num_complex::Complex32;
use std::f64::consts::PI;
use std::sync::OnceLock;

pub const SAMPLE_RATE: usize = 16_000;
pub const FRAME_LENGTH: usize = 400; // 25 ms @ 16 kHz
pub const FRAME_SHIFT: usize = 160; // 10 ms @ 16 kHz
pub const FFT_SIZE: usize = 512;
pub const NUM_BINS: usize = 80;
const PREEMPH_COEFF: f32 = 0.97;
const LOW_FREQ: f32 = 20.0;
const HIGH_FREQ: f32 = 7600.0; // Nyquist (8000) - 400.0

struct MelBin {
    first_index: usize,
    weights: Vec<f32>,
}

struct FbankTables {
    povey_window: [f32; FRAME_LENGTH],
    bit_rev: [usize; FFT_SIZE / 2],
    twiddles_256: Vec<Complex32>, // packed twiddles for radix-2 256-pt complex FFT
    rfft_twiddles: [Complex32; FFT_SIZE / 2],
    mel_bins: Vec<MelBin>,
}

static TABLES: OnceLock<FbankTables> = OnceLock::new();

#[inline]
fn mel_scale(freq: f32) -> f32 {
    1127.0 * (1.0 + freq / 700.0).ln()
}

fn get_tables() -> &'static FbankTables {
    TABLES.get_or_init(|| {
        // 1. Povey window: (0.5 - 0.5 * cos(2*pi*n/(N-1)))^0.85
        let mut povey_window = [0.0f32; FRAME_LENGTH];
        let denom = (FRAME_LENGTH - 1) as f64;
        for (n, w) in povey_window.iter_mut().enumerate() {
            let a = 0.5 - 0.5 * (2.0 * PI * (n as f64) / denom).cos();
            *w = a.powf(0.85) as f32;
        }

        // 2. Half-size (N/2 = 256) complex FFT tables for fast 512-point real FFT
        const HALF: usize = FFT_SIZE / 2; // 256 = 2^8
        let mut bit_rev = [0usize; HALF];
        for i in 0..HALF {
            bit_rev[i] = i.reverse_bits() >> (usize::BITS - 8);
        }

        let mut twiddles_256 = Vec::with_capacity(HALF);
        let mut len = 2;
        while len <= HALF {
            let half_len = len / 2;
            let step = -2.0 * PI / (len as f64);
            for k in 0..half_len {
                let ang = step * (k as f64);
                twiddles_256.push(Complex32::new(ang.cos() as f32, ang.sin() as f32));
            }
            len <<= 1;
        }

        let mut rfft_twiddles = [Complex32::new(0.0, 0.0); HALF];
        for (k, tw) in rfft_twiddles.iter_mut().enumerate() {
            let ang = -2.0 * PI * (k as f64) / (FFT_SIZE as f64);
            *tw = Complex32::new(ang.cos() as f32, ang.sin() as f32);
        }

        // 3. Kaldi Mel filterbank (80 triangular filters over FFT bins 0..256)
        let fft_bin_width = (SAMPLE_RATE as f32) / (FFT_SIZE as f32);
        let mel_low = mel_scale(LOW_FREQ);
        let mel_high = mel_scale(HIGH_FREQ);
        let mel_delta = (mel_high - mel_low) / ((NUM_BINS + 1) as f32);

        let mut mel_bins = Vec::with_capacity(NUM_BINS);
        for bin in 0..NUM_BINS {
            let left_mel = mel_low + (bin as f32) * mel_delta;
            let center_mel = mel_low + ((bin + 1) as f32) * mel_delta;
            let right_mel = mel_low + ((bin + 2) as f32) * mel_delta;

            let mut first_index = None;
            let mut weights = Vec::new();
            for i in 0..HALF {
                let freq = fft_bin_width * (i as f32);
                let mel = mel_scale(freq);
                if mel > left_mel && mel < right_mel {
                    let w = if mel <= center_mel {
                        (mel - left_mel) / (center_mel - left_mel)
                    } else {
                        (right_mel - mel) / (right_mel - center_mel)
                    };
                    if w > 0.0 {
                        if first_index.is_none() {
                            first_index = Some(i);
                        }
                        weights.push(w);
                    }
                } else if first_index.is_some() {
                    break;
                }
            }
            mel_bins.push(MelBin {
                first_index: first_index.unwrap_or(0),
                weights,
            });
        }

        FbankTables {
            povey_window,
            bit_rev,
            twiddles_256,
            rfft_twiddles,
            mel_bins,
        }
    })
}

#[inline]
fn real_fft_power_512(real_in: &[f32; FFT_SIZE], tables: &FbankTables, power_out: &mut [f32; FFT_SIZE / 2]) {
    const HALF: usize = FFT_SIZE / 2; // 256
    let mut z = [Complex32::new(0.0, 0.0); HALF];
    for i in 0..HALF {
        let j = tables.bit_rev[i];
        z[i] = Complex32::new(real_in[2 * j], real_in[2 * j + 1]);
    }

    let mut tw_offset = 0;
    let mut len = 2;
    while len <= HALF {
        let half_len = len / 2;
        let tws = &tables.twiddles_256[tw_offset..tw_offset + half_len];
        for base in (0..HALF).step_by(len) {
            for k in 0..half_len {
                let u = z[base + k];
                let v = z[base + k + half_len] * tws[k];
                z[base + k] = u + v;
                z[base + k + half_len] = u - v;
            }
        }
        tw_offset += half_len;
        len <<= 1;
    }

    // Unpack 256-pt complex DFT Z[k] into 512-pt real DFT X[k] for k = 0..256
    let dc = z[0].re + z[0].im;
    power_out[0] = dc * dc;

    for k in 1..HALF {
        let zk = z[k];
        let znk_conj = z[HALF - k].conj();
        let even = (zk + znk_conj) * 0.5;
        let odd = (zk - znk_conj) * Complex32::new(0.0, -0.5);
        let xk = even + tables.rfft_twiddles[k] * odd;
        power_out[k] = xk.norm_sqr();
    }
}

/// Number of Kaldi Fbank frames for `num_samples` (`snip_edges = false`).
#[inline]
pub fn num_fbank_frames(num_samples: usize) -> usize {
    if num_samples == 0 {
        0
    } else {
        (num_samples + FRAME_SHIFT / 2) / FRAME_SHIFT
    }
}

/// Kaldi boundary reflection for `snip_edges = false` (`feature-window.cc: ExtractWindow`).
#[inline]
fn reflect_index(mut idx: isize, n: isize) -> usize {
    while idx < 0 || idx >= n {
        if idx < 0 {
            idx = -idx - 1;
        } else {
            idx = 2 * n - 1 - idx;
        }
    }
    idx as usize
}

/// Compute `[num_frames, 80]` log-Mel Fbank with utterance-level `global-mean` CMVN subtraction.
/// Returns `(num_frames, features_flat)`.
pub fn compute_fbank_cmvn(samples: &[f32]) -> Option<(usize, Vec<f32>)> {
    let n_samples = samples.len();
    let num_frames = num_fbank_frames(n_samples);
    if num_frames == 0 {
        return None;
    }

    let tables = get_tables();
    let mut feats = vec![0.0f32; num_frames * NUM_BINS];
    let mut mean = [0.0f64; NUM_BINS];

    let mut buf = [0.0f32; FFT_SIZE];
    let mut power = [0.0f32; FFT_SIZE / 2];
    let inv_len = 1.0f32 / (FRAME_LENGTH as f32);
    let center_offset = ((FRAME_LENGTH / 2) - (FRAME_SHIFT / 2)) as isize; // 120
    let n_isize = n_samples as isize;

    for m in 0..num_frames {
        let first_sample = (m as isize) * (FRAME_SHIFT as isize) - center_offset;

        // 1. Extract window with reflection padding + compute DC offset
        let mut sum = 0.0f32;
        if first_sample >= 0 && (first_sample as usize) + FRAME_LENGTH <= n_samples {
            let u0 = first_sample as usize;
            buf[..FRAME_LENGTH].copy_from_slice(&samples[u0..u0 + FRAME_LENGTH]);
            for &s in &buf[..FRAME_LENGTH] {
                sum += s;
            }
        } else {
            for i in 0..FRAME_LENGTH {
                let s = samples[reflect_index(first_sample + (i as isize), n_isize)];
                buf[i] = s;
                sum += s;
            }
        }

        let dc = sum * inv_len;
        for v in &mut buf[..FRAME_LENGTH] {
            *v -= dc;
        }

        // 2. Pre-emphasis (reverse in-place) + Povey window
        for i in (1..FRAME_LENGTH).rev() {
            buf[i] = (buf[i] - PREEMPH_COEFF * buf[i - 1]) * tables.povey_window[i];
        }
        buf[0] = (buf[0] - PREEMPH_COEFF * buf[0]) * tables.povey_window[0];
        buf[FRAME_LENGTH..FFT_SIZE].fill(0.0);

        // 3. 512-point real FFT power spectrum
        real_fft_power_512(&buf, tables, &mut power);

        // 4. 80 Mel bins + natural log
        let row = &mut feats[m * NUM_BINS..(m + 1) * NUM_BINS];
        for (b, mel_bin) in tables.mel_bins.iter().enumerate() {
            let mut energy = 0.0f32;
            let p_slice = &power[mel_bin.first_index..mel_bin.first_index + mel_bin.weights.len()];
            for (&w, &p) in mel_bin.weights.iter().zip(p_slice.iter()) {
                energy += w * p;
            }
            let log_e = energy.max(f32::EPSILON).ln();
            row[b] = log_e;
            mean[b] += log_e as f64;
        }
    }

    // 5. Global-mean CMVN across frames
    let inv_frames = 1.0f64 / (num_frames as f64);
    let mut mean_f32 = [0.0f32; NUM_BINS];
    for b in 0..NUM_BINS {
        mean_f32[b] = (mean[b] * inv_frames) as f32;
    }
    for m in 0..num_frames {
        let row = &mut feats[m * NUM_BINS..(m + 1) * NUM_BINS];
        for b in 0..NUM_BINS {
            row[b] -= mean_f32[b];
        }
    }

    Some((num_frames, feats))
}
