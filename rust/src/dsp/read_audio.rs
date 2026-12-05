//! Fast multi-threaded audio decoder for Guzz `audio_io.read_audio`.
//! Uses Symphonia (pure Rust demuxer + AAC/MP3/FLAC/WAV/OGG/ALAC/PCM decoders) + Rayon
//! to decode packets in parallel across all CPU cores, downmix to mono, and apply
//! anti-aliased Kaiser-windowed sinc resampling directly into a NumPy float32 array.
//!
//! For large ISO BMFF (.m4a/.mp4) files, includes an O(N) zero-copy moov/stbl sample
//! indexer to bypass symphonia-format-isomp4's O(N*M) stts linear scan on long files.
//!
//! Returns `None` when a format/codec/track is unsupported so Python seamlessly falls back to ffmpeg.

use rayon::prelude::*;
use std::f64::consts::PI;
use std::fs::File;
use std::io::{Read, Seek, SeekFrom};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::mpsc::{RecvTimeoutError, channel};
use std::time::{Duration, Instant};
use symphonia::core::audio::{AudioBufferRef, Signal};
use symphonia::core::codecs::{
    CODEC_TYPE_AAC, CODEC_TYPE_MP3, CODEC_TYPE_VORBIS, CodecParameters, CodecType, DecoderOptions,
};
use symphonia::core::errors::Error as SymphoniaError;
use symphonia::core::formats::{FormatOptions, Packet};
use symphonia::core::io::MediaSourceStream;
use symphonia::core::meta::MetadataOptions;
use symphonia::core::probe::Hint;

/// Nguồn cần giải mã: đường dẫn (bản PC, tệp trên Android có quyền đọc) hoặc tệp đã mở sẵn (Android: bộ mô tả tệp của
/// content:// do Kotlin mở, không có đường dẫn để `File::open`).
pub enum DecodeInput<'a> {
    Path(&'a str),
    /// [ext_hint]: đuôi tệp (không cần dấu chấm) lấy từ tên / MIME, để bộ dò định dạng thử đúng định dạng trước.
    File { file: File, ext_hint: Option<&'a str> },
}

/// Móc kiểm dừng / báo tiến độ. Chỉ được gọi trên luồng đã gọi [decode_input_rust] (luồng JNI gắn sẵn JVM), không bao
/// giờ từ luồng rayon.
pub trait DecodeHooks {
    fn should_stop(&self) -> bool;
    /// [fraction] trong [0, 1], thô (vài mốc + phần song song đã xong).
    fn on_progress(&self, fraction: f64);
}

/// Người dùng Dừng giữa lúc giải mã (khác `None` = "không hỗ trợ, dùng bộ giải mã khác").
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DecodeStopped;

/// Cờ dừng và đếm phần song song đã xong, chia sẻ giữa luồng gọi (hỏi dừng, báo tiến độ) và các luồng rayon.
#[derive(Default)]
struct ParCtl {
    cancel: AtomicBool,
    decode_done: AtomicUsize,
    decode_total: AtomicUsize,
    resample_done: AtomicUsize,
    resample_total: AtomicUsize,
}

impl ParCtl {
    #[inline]
    fn cancelled(&self) -> bool {
        self.cancel.load(Ordering::Relaxed)
    }

    /// Phần đã xong của khâu song song: giải mã nặng hơn resample nhiều nên tính 80 / 20.
    fn fraction(&self) -> f64 {
        fn ratio(done: &AtomicUsize, total: &AtomicUsize) -> f64 {
            let t = total.load(Ordering::Relaxed);
            if t == 0 {
                0.0
            } else {
                (done.load(Ordering::Relaxed) as f64 / t as f64).min(1.0)
            }
        }
        0.8 * ratio(&self.decode_done, &self.decode_total) + 0.2 * ratio(&self.resample_done, &self.resample_total)
    }
}

/// Chu kỳ luồng gọi hỏi dừng / báo tiến độ trong lúc các luồng rayon giải mã.
const HOOK_POLL: Duration = Duration::from_millis(200);

/// Chạy [work] (phần song song) và, nếu có [hooks], để luồng gọi hỏi dừng / báo tiến độ trong lúc chờ: callback của
/// Kotlin chỉ gọi được từ luồng đã gắn JVM, nên [work] chạy ở luồng phụ (rayon lấy luồng từ pool chung như cũ), luồng
/// gọi chỉ chờ. Không có [hooks] (bản PC) thì chạy thẳng như trước.
fn run_parallel<T: Send>(
    hooks: Option<&dyn DecodeHooks>,
    ctl: &ParCtl,
    base: f64,
    work: impl FnOnce() -> T + Send,
) -> T {
    let Some(h) = hooks else {
        return work();
    };
    std::thread::scope(|s| {
        let (tx, rx) = channel::<()>();
        let handle = s.spawn(move || {
            let r = work();
            let _ = tx.send(());
            r
        });
        let mut stop_asked = false;
        loop {
            match rx.recv_timeout(HOOK_POLL) {
                Err(RecvTimeoutError::Timeout) => {
                    if stop_asked {
                        continue;
                    }
                    if h.should_stop() {
                        // Các luồng rayon thấy cờ ở gói kế tiếp và bỏ dở; vẫn chờ chúng thoát hẳn rồi mới trả về.
                        stop_asked = true;
                        ctl.cancel.store(true, Ordering::Relaxed);
                    } else {
                        h.on_progress(base + (1.0 - base) * ctl.fraction());
                    }
                }
                // Xong (Ok) hoặc luồng phụ panic (kênh đóng): join bên dưới.
                _ => break,
            }
        }
        match handle.join() {
            Ok(r) => r,
            Err(payload) => std::panic::resume_unwind(payload),
        }
    })
}

/// Convert any Symphonia AudioBufferRef into mono f32 samples in [-1, 1] and append to `dst`,
/// applying packet trim_start / trim_end when non-zero.
fn append_mono_f32(buf: AudioBufferRef<'_>, trim_start: usize, trim_end: usize, dst: &mut Vec<f32>) {
    let frames = buf.frames();
    if frames == 0 {
        return;
    }
    let start = trim_start.min(frames);
    let end = frames.saturating_sub(trim_end).max(start);
    if start >= end {
        return;
    }
    let channels = buf.spec().channels.count();
    if channels == 0 {
        return;
    }
    let inv_ch = 1.0f32 / (channels as f32);
    let count = end - start;
    dst.reserve(count);

    match buf {
        AudioBufferRef::F32(b) => {
            if channels == 1 {
                dst.extend_from_slice(&b.chan(0)[start..end]);
            } else if channels == 2 {
                let l = &b.chan(0)[start..end];
                let r = &b.chan(1)[start..end];
                for i in 0..count {
                    dst.push(0.5 * (l[i] + r[i]));
                }
            } else {
                for i in start..end {
                    let mut acc = 0.0f32;
                    for c in 0..channels {
                        acc += b.chan(c)[i];
                    }
                    dst.push(acc * inv_ch);
                }
            }
        }
        AudioBufferRef::S16(b) => {
            const SCALE: f32 = 1.0 / 32768.0;
            if channels == 1 {
                for &s in &b.chan(0)[start..end] {
                    dst.push((s as f32) * SCALE);
                }
            } else if channels == 2 {
                let l = &b.chan(0)[start..end];
                let r = &b.chan(1)[start..end];
                let s2 = 0.5 * SCALE;
                for i in 0..count {
                    dst.push(((l[i] as f32) + (r[i] as f32)) * s2);
                }
            } else {
                let sc = inv_ch * SCALE;
                for i in start..end {
                    let mut acc = 0.0f32;
                    for c in 0..channels {
                        acc += b.chan(c)[i] as f32;
                    }
                    dst.push(acc * sc);
                }
            }
        }
        AudioBufferRef::S32(b) => {
            const SCALE: f32 = 1.0 / 2147483648.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += b.chan(c)[i] as f32;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::S24(b) => {
            const SCALE: f32 = 1.0 / 8388608.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += b.chan(c)[i].inner() as f32;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::F64(b) => {
            let sc = inv_ch as f64;
            for i in start..end {
                let mut acc = 0.0f64;
                for c in 0..channels {
                    acc += b.chan(c)[i];
                }
                dst.push((acc * sc) as f32);
            }
        }
        AudioBufferRef::U8(b) => {
            const SCALE: f32 = 1.0 / 128.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += (b.chan(c)[i] as f32) - 128.0;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::U16(b) => {
            const SCALE: f32 = 1.0 / 32768.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += (b.chan(c)[i] as f32) - 32768.0;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::U24(b) => {
            const SCALE: f32 = 1.0 / 8388608.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += (b.chan(c)[i].inner() as f32) - 8388608.0;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::U32(b) => {
            const SCALE: f32 = 1.0 / 2147483648.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += (b.chan(c)[i] as f32) - 2147483648.0;
                }
                dst.push(acc * sc);
            }
        }
        AudioBufferRef::S8(b) => {
            const SCALE: f32 = 1.0 / 128.0;
            let sc = inv_ch * SCALE;
            for i in start..end {
                let mut acc = 0.0f32;
                for c in 0..channels {
                    acc += b.chan(c)[i] as f32;
                }
                dst.push(acc * sc);
            }
        }
    }
}

/// Modified Bessel function of the first kind I0(x) for Kaiser window design.
fn bessel_i0(x: f64) -> f64 {
    let mut sum = 1.0f64;
    let mut term = 1.0f64;
    let half_x = 0.5 * x;
    for k in 1..32 {
        term *= (half_x / (k as f64)).powi(2);
        sum += term;
        if term < 1e-16 * sum {
            break;
        }
    }
    sum
}

/// Build symmetric anti-aliased Kaiser-windowed sinc FIR kernel for exact integer decimation `ratio`.
/// Cutoff at 0.94 * Nyquist_out, beta = 7.0 (~75 dB stopband attenuation).
fn build_decimation_kernel(ratio: usize) -> Vec<f32> {
    let half = 12 * ratio; // e.g. 36 for 3:1 -> 73 taps
    let len = 2 * half + 1;
    let cutoff = 0.94 / (ratio as f64);
    let beta = 7.0f64;
    let inv_i0 = 1.0 / bessel_i0(beta);
    let mut k = vec![0.0f64; len];
    let mut sum = 0.0f64;
    for i in 0..len {
        let d = (i as f64) - (half as f64);
        let sinc = if d == 0.0 {
            2.0 * cutoff
        } else {
            (2.0 * PI * cutoff * d).sin() / (PI * d)
        };
        let norm = d / (half as f64);
        let win = bessel_i0(beta * (1.0 - norm * norm).max(0.0).sqrt()) * inv_i0;
        let val = sinc * win;
        k[i] = val;
        sum += val;
    }
    k.into_iter().map(|v| (v / sum) as f32).collect()
}

/// Polyphase Kaiser-windowed sinc table for arbitrary sample rate conversion `src_sr -> dst_sr`.
struct PolyphaseTable {
    n_phases: usize,
    taps: usize,
    half: isize,
    weights: Vec<f32>,
}

impl PolyphaseTable {
    fn new(src_sr: u32, dst_sr: u32) -> Self {
        let n_phases = 256usize;
        let ratio = (src_sr as f64) / (dst_sr as f64);
        let scale = ratio.max(1.0);
        let half_out = 12usize;
        let half = (half_out as f64 * scale).ceil() as usize;
        let taps = 2 * half;
        let cutoff = 0.94 / scale;
        let beta = 7.0f64;
        let inv_i0 = 1.0 / bessel_i0(beta);
        let mut weights = vec![0.0f32; (n_phases + 1) * taps];

        for p in 0..=n_phases {
            let frac = (p as f64) / (n_phases as f64);
            let mut row = vec![0.0f64; taps];
            let mut sum = 0.0f64;
            for j in 0..taps {
                let offset = (j as isize) - (half as isize) + 1;
                let d = (offset as f64) - frac;
                let sinc = if d.abs() < 1e-12 {
                    2.0 * cutoff
                } else {
                    (2.0 * PI * cutoff * d).sin() / (PI * d)
                };
                let norm = d / (half as f64);
                let win = if norm.abs() >= 1.0 {
                    0.0
                } else {
                    bessel_i0(beta * (1.0 - norm * norm).sqrt()) * inv_i0
                };
                let v = sinc * win;
                row[j] = v;
                sum += v;
            }
            let base = p * taps;
            let inv_sum = if sum.abs() > 1e-12 { 1.0 / sum } else { 1.0 };
            for j in 0..taps {
                weights[base + j] = (row[j] * inv_sum) as f32;
            }
        }
        Self {
            n_phases,
            taps,
            half: half as isize,
            weights,
        }
    }
}

fn resample_segment_decimate(
    src: &[f32],
    src_base: isize,
    total_src_len: isize,
    ratio: usize,
    kernel: &[f32],
    out_start: usize,
    out_end: usize,
) -> Vec<f32> {
    let half = (kernel.len() / 2) as isize;
    let klen = kernel.len();
    let n_out = out_end.saturating_sub(out_start);
    let mut out = Vec::with_capacity(n_out);
    let src_len = src.len() as isize;

    for out_idx in out_start..out_end {
        let center_global = (out_idx * ratio) as isize;
        let start_global = center_global - half;
        let local_start = start_global - src_base;
        if local_start >= 0 && local_start + (klen as isize) <= src_len {
            let ls = local_start as usize;
            let slice = &src[ls..ls + klen];
            let mut acc = 0.0f32;
            for j in 0..klen {
                acc += slice[j] * kernel[j];
            }
            out.push(acc);
        } else {
            let mut acc = 0.0f32;
            for j in 0..klen {
                let g = start_global + (j as isize);
                if g >= 0 && g < total_src_len {
                    let l = g - src_base;
                    if l >= 0 && l < src_len {
                        acc += src[l as usize] * kernel[j];
                    }
                }
            }
            out.push(acc);
        }
    }
    out
}

fn resample_segment_poly(
    src: &[f32],
    src_base: isize,
    total_src_len: isize,
    src_sr: u32,
    dst_sr: u32,
    table: &PolyphaseTable,
    out_start: usize,
    out_end: usize,
) -> Vec<f32> {
    let step = (src_sr as f64) / (dst_sr as f64);
    let n_out = out_end.saturating_sub(out_start);
    let mut out = Vec::with_capacity(n_out);
    let src_len = src.len() as isize;
    let taps = table.taps;
    let half = table.half;
    let n_phases_f = table.n_phases as f64;

    for out_idx in out_start..out_end {
        let pos = (out_idx as f64) * step;
        let base_i = pos.floor() as isize;
        let frac = pos - (base_i as f64);
        let p_f = frac * n_phases_f;
        let p0 = (p_f.floor() as usize).min(table.n_phases - 1);
        let pf = (p_f - (p0 as f64)) as f32;
        let one_m_pf = 1.0 - pf;
        let w0 = &table.weights[p0 * taps..(p0 + 1) * taps];
        let w1 = &table.weights[(p0 + 1) * taps..(p0 + 2) * taps];

        let start_global = base_i - half + 1;
        let local_start = start_global - src_base;
        if local_start >= 0 && local_start + (taps as isize) <= src_len {
            let ls = local_start as usize;
            let slice = &src[ls..ls + taps];
            let mut acc0 = 0.0f32;
            let mut acc1 = 0.0f32;
            for j in 0..taps {
                let s = slice[j];
                acc0 += s * w0[j];
                acc1 += s * w1[j];
            }
            out.push(acc0 * one_m_pf + acc1 * pf);
        } else {
            let mut acc0 = 0.0f32;
            let mut acc1 = 0.0f32;
            for j in 0..taps {
                let g = start_global + (j as isize);
                if g >= 0 && g < total_src_len {
                    let l = g - src_base;
                    if l >= 0 && l < src_len {
                        let s = src[l as usize];
                        acc0 += s * w0[j];
                        acc1 += s * w1[j];
                    }
                }
            }
            out.push(acc0 * one_m_pf + acc1 * pf);
        }
    }
    out
}

fn warm_packets_for_codec(codec: CodecType) -> usize {
    match codec {
        CODEC_TYPE_AAC => 2,
        CODEC_TYPE_MP3 => 10,
        CODEC_TYPE_VORBIS => 2,
        _ => 0,
    }
}

// ---------------------------------------------------------------------------
// Fast O(N) zero-copy ISO BMFF (MP4 / M4A) sample table indexer
// ---------------------------------------------------------------------------

#[derive(Clone, Copy)]
struct SampleSlice {
    offset: usize,
    size: usize,
}

#[inline]
fn be_u32(b: &[u8], off: usize) -> Option<u32> {
    let s = b.get(off..off + 4)?;
    Some(u32::from_be_bytes([s[0], s[1], s[2], s[3]]))
}

#[inline]
fn be_u64(b: &[u8], off: usize) -> Option<u64> {
    let s = b.get(off..off + 8)?;
    Some(u64::from_be_bytes([s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7]]))
}

#[inline]
fn be_i32(b: &[u8], off: usize) -> Option<i32> {
    let s = b.get(off..off + 4)?;
    Some(i32::from_be_bytes([s[0], s[1], s[2], s[3]]))
}

#[inline]
fn be_i64(b: &[u8], off: usize) -> Option<i64> {
    let s = b.get(off..off + 8)?;
    Some(i64::from_be_bytes([s[0], s[1], s[2], s[3], s[4], s[5], s[6], s[7]]))
}

struct Mp4BoxIter<'a> {
    buf: &'a [u8],
    pos: usize,
    end: usize,
}

impl<'a> Mp4BoxIter<'a> {
    fn new(buf: &'a [u8], start: usize, end: usize) -> Self {
        Self {
            buf,
            pos: start,
            end: end.min(buf.len()),
        }
    }
}

impl<'a> Iterator for Mp4BoxIter<'a> {
    type Item = ([u8; 4], usize, usize); // (type, payload_start, box_end)

    fn next(&mut self) -> Option<Self::Item> {
        if self.pos + 8 > self.end {
            return None;
        }
        let sz32 = be_u32(self.buf, self.pos)? as u64;
        let typ: [u8; 4] = self.buf.get(self.pos + 4..self.pos + 8)?.try_into().ok()?;
        let (hdr, box_size) = if sz32 == 1 {
            let sz64 = be_u64(self.buf, self.pos + 8)?;
            (16usize, sz64)
        } else if sz32 == 0 {
            (8usize, (self.end - self.pos) as u64)
        } else {
            (8usize, sz32)
        };
        if box_size < (hdr as u64) {
            return None;
        }
        let next_pos = (self.pos as u64).checked_add(box_size)? as usize;
        if next_pos > self.end {
            return None;
        }
        let payload_start = self.pos + hdr;
        self.pos = next_pos;
        Some((typ, payload_start, next_pos))
    }
}

struct Mp4SampleIndex {
    samples: Vec<SampleSlice>,
    trim_start_total: usize,
    trim_end_total: Option<usize>,
}

/// Build O(N) sample slice list for the `chosen_audio_idx`-th audio (`soun`) track
/// from a non-fragmented MP4/M4A buffer.
fn index_mp4_track_fast(bytes: &[u8], chosen_audio_idx: usize) -> Option<Mp4SampleIndex> {
    let mut moov_range: Option<(usize, usize)> = None;
    for (typ, p_start, b_end) in Mp4BoxIter::new(bytes, 0, bytes.len()) {
        if &typ == b"moof" {
            return None; // Fragmented MP4: use Symphonia demuxer
        }
        if &typ == b"moov" {
            moov_range = Some((p_start, b_end));
        }
    }
    let (moov_s, moov_e) = moov_range?;

    let mut mvhd_timescale: Option<u32> = None;
    let mut matched_trak: Option<(usize, usize)> = None;
    let mut matched_mdhd_ts: Option<u32> = None;
    let mut matched_elst: Option<(usize, usize)> = None;
    let mut matched_stbl: Option<(usize, usize)> = None;
    let mut sound_idx = 0usize;

    for (typ, p_start, b_end) in Mp4BoxIter::new(bytes, moov_s, moov_e) {
        if &typ == b"mvhd" {
            let ver = *bytes.get(p_start)?;
            mvhd_timescale = if ver == 0 {
                be_u32(bytes, p_start + 12)
            } else {
                be_u32(bytes, p_start + 20)
            };
        } else if &typ == b"trak" {
            let mut mdhd_ts: Option<u32> = None;
            let mut elst_r: Option<(usize, usize)> = None;
            let mut stbl_r: Option<(usize, usize)> = None;
            let mut is_sound = false;

            for (t2, s2, e2) in Mp4BoxIter::new(bytes, p_start, b_end) {
                if &t2 == b"edts" {
                    for (t3, s3, e3) in Mp4BoxIter::new(bytes, s2, e2) {
                        if &t3 == b"elst" {
                            elst_r = Some((s3, e3));
                        }
                    }
                } else if &t2 == b"mdia" {
                    for (t3, s3, e3) in Mp4BoxIter::new(bytes, s2, e2) {
                        if &t3 == b"mdhd" {
                            let ver = *bytes.get(s3)?;
                            mdhd_ts = if ver == 0 {
                                be_u32(bytes, s3 + 12)
                            } else {
                                be_u32(bytes, s3 + 20)
                            };
                        } else if &t3 == b"hdlr" {
                            // FullBox (4) + pre_defined (4) + handler_type (4)
                            if bytes.get(s3 + 8..s3 + 12) == Some(b"soun") {
                                is_sound = true;
                            }
                        } else if &t3 == b"minf" {
                            for (t4, s4, e4) in Mp4BoxIter::new(bytes, s3, e3) {
                                if &t4 == b"stbl" {
                                    stbl_r = Some((s4, e4));
                                }
                            }
                        }
                    }
                }
            }

            if is_sound {
                if sound_idx == chosen_audio_idx {
                    matched_trak = Some((p_start, b_end));
                    matched_mdhd_ts = mdhd_ts;
                    matched_elst = elst_r;
                    matched_stbl = stbl_r;
                    break;
                }
                sound_idx += 1;
            }
        }
    }

    let _ = matched_trak?;
    let mdhd_timescale = matched_mdhd_ts;
    let elst_range = matched_elst;
    let (stbl_s, stbl_e) = matched_stbl?;
    let mut stsc_range: Option<(usize, usize)> = None;
    let mut stsz_range: Option<(usize, usize)> = None;
    let mut stco_range: Option<(usize, usize, bool)> = None; // (start, end, is_co64)

    for (typ, p_start, b_end) in Mp4BoxIter::new(bytes, stbl_s, stbl_e) {
        match &typ {
            b"stsc" => stsc_range = Some((p_start, b_end)),
            b"stsz" => stsz_range = Some((p_start, b_end)),
            b"stz2" => return None, // compact sample sizes: rare, fall back
            b"stco" => stco_range = Some((p_start, b_end, false)),
            b"co64" => stco_range = Some((p_start, b_end, true)),
            _ => {}
        }
    }

    let (stsz_s, stsz_e) = stsz_range?;
    let (stsc_s, stsc_e) = stsc_range?;
    let (stco_s, stco_e, is_co64) = stco_range?;

    // Parse stsz
    let default_sample_size = be_u32(bytes, stsz_s + 4)?;
    let sample_count = be_u32(bytes, stsz_s + 8)? as usize;
    if sample_count == 0 {
        return None;
    }
    if default_sample_size == 0 && stsz_s + 12 + sample_count * 4 > stsz_e {
        return None;
    }

    // Parse stco / co64
    let chunk_count = be_u32(bytes, stco_s + 4)? as usize;
    let chunk_entry_sz = if is_co64 { 8 } else { 4 };
    if chunk_count == 0 || stco_s + 8 + chunk_count * chunk_entry_sz > stco_e {
        return None;
    }
    let mut chunk_offsets = Vec::with_capacity(chunk_count);
    for ci in 0..chunk_count {
        let off = if is_co64 {
            be_u64(bytes, stco_s + 8 + ci * 8)?
        } else {
            be_u32(bytes, stco_s + 8 + ci * 4)? as u64
        };
        chunk_offsets.push(off);
    }

    // Parse stsc
    let stsc_count = be_u32(bytes, stsc_s + 4)? as usize;
    if stsc_count == 0 || stsc_s + 8 + stsc_count * 12 > stsc_e {
        return None;
    }
    let mut stsc_entries = Vec::with_capacity(stsc_count);
    for si in 0..stsc_count {
        let base = stsc_s + 8 + si * 12;
        let first_chunk = be_u32(bytes, base)?;
        let samples_per_chunk = be_u32(bytes, base + 4)?;
        let sdi = be_u32(bytes, base + 8)?;
        if first_chunk == 0 || sdi != 1 {
            // Multiple sample descriptions: fall back
            return None;
        }
        stsc_entries.push((first_chunk as usize, samples_per_chunk as usize));
    }

    // Build all sample slices in O(N)
    let mut samples = Vec::with_capacity(sample_count);
    let mut sample_idx = 0usize;
    let mut stsc_idx = 0usize;

    for ci in 0..chunk_count {
        let chunk_num = ci + 1;
        while stsc_idx + 1 < stsc_entries.len() && chunk_num >= stsc_entries[stsc_idx + 1].0 {
            stsc_idx += 1;
        }
        let spc = stsc_entries[stsc_idx].1;
        let mut cur_off = chunk_offsets[ci] as usize;
        for _ in 0..spc {
            if sample_idx >= sample_count {
                break;
            }
            let sz = if default_sample_size != 0 {
                default_sample_size as usize
            } else {
                be_u32(bytes, stsz_s + 12 + sample_idx * 4)? as usize
            };
            let end_off = cur_off.checked_add(sz)?;
            if end_off > bytes.len() {
                return None;
            }
            samples.push(SampleSlice {
                offset: cur_off,
                size: sz,
            });
            cur_off = end_off;
            sample_idx += 1;
        }
    }

    if samples.len() != sample_count {
        return None;
    }

    // Parse optional elst for gapless priming delay & end trim
    let mut trim_start_total = 0usize;
    let mut trim_end_total: Option<usize> = None;
    if let Some((elst_s, elst_e)) = elst_range {
        let ver = *bytes.get(elst_s)?;
        let entry_cnt = be_u32(bytes, elst_s + 4)? as usize;
        let mvhd_ts = mvhd_timescale? as u64;
        let mdhd_ts = mdhd_timescale? as u64;
        if mvhd_ts == 0 || mdhd_ts == 0 {
            return None;
        }
        let entry_sz = if ver == 1 { 20 } else { 12 };
        if elst_s + 8 + entry_cnt * entry_sz > elst_e {
            return None;
        }
        let mut active: Option<(u64, i64)> = None;
        for ei in 0..entry_cnt {
            let base = elst_s + 8 + ei * entry_sz;
            let (seg_dur, media_time) = if ver == 1 {
                (be_u64(bytes, base)?, be_i64(bytes, base + 8)?)
            } else {
                (be_u32(bytes, base)? as u64, be_i32(bytes, base + 4)? as i64)
            };
            if media_time < 0 {
                // Empty edit
                continue;
            }
            if active.is_some() {
                // Multi-segment edit list: fall back to Symphonia
                return None;
            }
            active = Some((seg_dur, media_time));
        }
        if let Some((seg_dur_mvhd, media_time)) = active {
            trim_start_total = media_time as usize;
            let seg_dur_mdhd = ((seg_dur_mvhd as u128) * (mdhd_ts as u128) / (mvhd_ts as u128)) as usize;
            trim_end_total = Some(trim_start_total + seg_dur_mdhd);
        }
    }

    Some(Mp4SampleIndex {
        samples,
        trim_start_total,
        trim_end_total,
    })
}

/// Fast single-pass parallel AAC decode + resample directly from `&[u8]` + `Mp4SampleIndex`.
fn decode_mp4_aac_parallel(
    bytes: &[u8],
    track_id: u32,
    codec_params: &CodecParameters,
    idx: &Mp4SampleIndex,
    src_sr: u32,
    target_sr: u32,
    ctl: &ParCtl,
) -> Option<Vec<f32>> {
    let n_pkts = idx.samples.len();
    if n_pkts < 256 || codec_params.codec != CODEC_TYPE_AAC {
        return None;
    }

    // Verify packet 0 decodes to exact 1024-sample AAC-LC frame (reject HE-AAC/SBR 2048-sample)
    let frame_len: usize = {
        let mut test_dec = symphonia::default::get_codecs()
            .make(codec_params, &DecoderOptions::default())
            .ok()?;
        let s0 = idx.samples[0];
        let pkt0 = Packet::new_from_slice(track_id, 0, 1024, &bytes[s0.offset..s0.offset + s0.size]);
        let decoded = test_dec.decode(&pkt0).ok()?;
        let fl = decoded.frames();
        if fl == 0 || fl > 2048 {
            return None;
        }
        fl
    };

    let raw_total = n_pkts * frame_len;
    if idx.trim_start_total >= raw_total {
        return None;
    }
    let trimmed_end_total = idx
        .trim_end_total
        .map(|end_pos| end_pos.min(raw_total))
        .unwrap_or(raw_total);
    if trimmed_end_total <= idx.trim_start_total {
        return None;
    }
    let total_src_samples = trimmed_end_total - idx.trim_start_total;
    let trim_start_global = idx.trim_start_total;

    let total_out_samples = if src_sr == target_sr {
        total_src_samples
    } else {
        (((total_src_samples as u64) * (target_sr as u64) + (src_sr as u64 / 2))
            / (src_sr as u64)) as usize
    };

    let is_exact_decim = src_sr != target_sr && (src_sr % target_sr == 0);
    let decim_ratio = if is_exact_decim { (src_sr / target_sr) as usize } else { 1 };
    let decim_kernel = if is_exact_decim {
        Some(build_decimation_kernel(decim_ratio))
    } else {
        None
    };
    let poly_table = if src_sr != target_sr && !is_exact_decim {
        Some(PolyphaseTable::new(src_sr, target_sr))
    } else {
        None
    };

    let hw = rayon::current_num_threads().max(1);
    // 16 phần mỗi luồng (trước đây 4): phần nhỏ hơn thì đệm `local_mono` (tần số gốc) của các phần đang giải mã cùng lúc
    // nhỏ hơn. Mỗi phần giải mã thêm gói mồi / halo nên kết quả không phụ thuộc số phần.
    let n_chunks = (hw * 16).min(n_pkts / 64).max(1);
    let pkts_per_chunk = n_pkts.div_ceil(n_chunks);
    let halo_pkts = 2usize;
    let warm = 2usize;

    // Giải mã và resample gộp trong cùng một phần: đếm cả hai cùng lúc.
    ctl.decode_total.store(n_chunks, Ordering::Relaxed);
    ctl.resample_total.store(n_chunks, Ordering::Relaxed);
    let decode_chunk = |ci: usize| -> Option<Vec<f32>> {
            let p_start = ci * pkts_per_chunk;
            if p_start >= n_pkts {
                return Some(Vec::new());
            }
            let p_end = (p_start + pkts_per_chunk).min(n_pkts);

            let raw_s = p_start * frame_len;
            let raw_e = p_end * frame_len;
            let src_start = raw_s.saturating_sub(trim_start_global).min(total_src_samples);
            let src_end = raw_e.saturating_sub(trim_start_global).min(total_src_samples);

            let out_start = if ci == 0 {
                0
            } else if src_sr == target_sr {
                src_start
            } else {
                (((src_start as u64) * (target_sr as u64) + (src_sr as u64 / 2))
                    / (src_sr as u64)) as usize
            };
            let out_end = if p_end == n_pkts {
                total_out_samples
            } else if src_sr == target_sr {
                src_end
            } else {
                (((src_end as u64) * (target_sr as u64) + (src_sr as u64 / 2))
                    / (src_sr as u64)) as usize
            };
            if out_start >= out_end {
                return Some(Vec::new());
            }

            let keep_start_pkt = p_start.saturating_sub(halo_pkts);
            let warm_start_pkt = keep_start_pkt.saturating_sub(warm);
            let keep_end_pkt = (p_end + halo_pkts).min(n_pkts);

            let mut dec = symphonia::default::get_codecs()
                .make(codec_params, &DecoderOptions::default())
                .ok()?;

            for pi in warm_start_pkt..keep_start_pkt {
                let s = idx.samples[pi];
                let pkt = Packet::new_from_slice(track_id, 0, frame_len as u64, &bytes[s.offset..s.offset + s.size]);
                let _ = dec.decode(&pkt);
            }

            let n_keep = keep_end_pkt - keep_start_pkt;
            let mut local_mono = Vec::with_capacity(n_keep * frame_len);
            for pi in keep_start_pkt..keep_end_pkt {
                if ctl.cancelled() {
                    return None;
                }
                let s = idx.samples[pi];
                let pkt = Packet::new_from_slice(track_id, 0, frame_len as u64, &bytes[s.offset..s.offset + s.size]);
                match dec.decode(&pkt) {
                    Ok(buf) => {
                        if buf.frames() != frame_len {
                            return None;
                        }
                        append_mono_f32(buf, 0, 0, &mut local_mono);
                    }
                    Err(SymphoniaError::DecodeError(_)) => {
                        local_mono.resize(local_mono.len() + frame_len, 0.0);
                    }
                    Err(_) => return None,
                }
            }

            // Global trimmed sample coordinate of local_mono[0]
            let raw_keep_start = keep_start_pkt * frame_len;
            let (slice_ref, src_base): (&[f32], isize) = if raw_keep_start < trim_start_global {
                let drop_head = (trim_start_global - raw_keep_start).min(local_mono.len());
                (&local_mono[drop_head..], 0isize)
            } else {
                (&local_mono[..], (raw_keep_start - trim_start_global) as isize)
            };

            if src_sr == target_sr {
                let ls = (src_start as isize - src_base) as usize;
                let le = (src_end as isize - src_base) as usize;
                Some(slice_ref[ls..le].to_vec())
            } else if let Some(ref k) = decim_kernel {
                Some(resample_segment_decimate(
                    slice_ref,
                    src_base,
                    total_src_samples as isize,
                    decim_ratio,
                    k,
                    out_start,
                    out_end,
                ))
            } else {
                let tbl = poly_table.as_ref().unwrap();
                Some(resample_segment_poly(
                    slice_ref,
                    src_base,
                    total_src_samples as isize,
                    src_sr,
                    target_sr,
                    tbl,
                    out_start,
                    out_end,
                ))
            }
    };
    let chunk_outputs: Option<Vec<Vec<f32>>> = (0..n_chunks)
        .into_par_iter()
        .map(|ci| {
            if ctl.cancelled() {
                return None;
            }
            let r = decode_chunk(ci);
            ctl.decode_done.fetch_add(1, Ordering::Relaxed);
            ctl.resample_done.fetch_add(1, Ordering::Relaxed);
            r
        })
        .collect();

    let parts = chunk_outputs?;
    let total_len: usize = parts.iter().map(|v| v.len()).sum();
    let mut result = Vec::with_capacity(total_len);
    for part in parts {
        result.extend_from_slice(&part);
    }
    Some(result)
}

/// Decode and resample a file in pure Rust. Returns `None` if unsupported (caller falls back to ffmpeg).
pub fn decode_file_rust(path: &str, target_sr: u32, track_idx: Option<usize>) -> Option<Vec<f32>> {
    // Không móc nên không thể bị Dừng: Err không xảy ra.
    decode_input_rust(DecodeInput::Path(path), target_sr, track_idx, None)
        .ok()
        .flatten()
}

/// Ngưỡng đọc cả tệp vào RAM (đường nhanh MP4 cần cả tệp); lớn hơn thì đọc dần từ tệp.
const IN_MEMORY_LIMIT: u64 = 512 * 1024 * 1024;

/// Như [decode_file_rust] nhưng nhận cả tệp đã mở (Android: bộ mô tả tệp) và móc dừng / tiến độ. `Ok(None)` = không hỗ
/// trợ (nơi gọi dùng bộ giải mã khác), `Err(DecodeStopped)` = [hooks] báo dừng. Toán giải mã / resample giữ nguyên.
pub fn decode_input_rust(
    input: DecodeInput<'_>,
    target_sr: u32,
    track_idx: Option<usize>,
    hooks: Option<&dyn DecodeHooks>,
) -> Result<Option<Vec<f32>>, DecodeStopped> {
    // `?` của bản cũ trên Option: không hỗ trợ thì trả Ok(None).
    macro_rules! some {
        ($e:expr) => {
            match $e {
                Some(v) => v,
                None => return Ok(None),
            }
        };
    }
    // Mốc thô trên luồng gọi: hỏi dừng rồi báo tiến độ.
    let checkpoint = |fraction: f64| -> Result<(), DecodeStopped> {
        if let Some(h) = hooks {
            if h.should_stop() {
                return Err(DecodeStopped);
            }
            h.on_progress(fraction);
        }
        Ok(())
    };

    let dbg = std::env::var_os("GUZZ_DECODE_TIMING").is_some();
    let t0 = Instant::now();
    let hint_ext: Option<String> = match &input {
        DecodeInput::Path(path) => std::path::Path::new(path)
            .extension()
            .and_then(|e| e.to_str())
            .map(str::to_owned),
        DecodeInput::File { ext_hint, .. } => ext_hint
            .map(|e| e.trim_start_matches('.').to_owned())
            .filter(|e| !e.is_empty()),
    };
    let (owned_bytes, stream_file): (Option<Vec<u8>>, Option<File>) = match input {
        DecodeInput::Path(path) => {
            let file = some!(File::open(path).ok());
            let file_len = file.metadata().map(|m| m.len()).unwrap_or(u64::MAX);
            if file_len <= IN_MEMORY_LIMIT {
                drop(file);
                (Some(some!(std::fs::read(path).ok())), None)
            } else {
                (None, Some(file))
            }
        }
        DecodeInput::File { mut file, .. } => {
            let file_len = file.metadata().map(|m| m.len()).unwrap_or(u64::MAX);
            // fd dup từ Kotlin chung vị trí đọc với bản gốc: về đầu tệp cho chắc.
            let _ = file.seek(SeekFrom::Start(0));
            if file_len <= IN_MEMORY_LIMIT {
                let mut bytes = Vec::new();
                some!(bytes.try_reserve_exact(file_len as usize).ok());
                some!(file.read_to_end(&mut bytes).ok());
                (Some(bytes), None)
            } else {
                (None, Some(file))
            }
        }
    };
    let t_io = t0.elapsed();
    checkpoint(0.05)?;

    // MediaSourceStream cần nguồn 'static: bọc đúng `Vec` đã đọc trong Arc (không chép; `Arc::from(slice)` sẽ chép cả
    // tệp thêm một lần). `shared_bytes` giữ tham chiếu cho đường nhanh MP4.
    let shared_bytes: Option<std::sync::Arc<Vec<u8>>> = owned_bytes.map(std::sync::Arc::new);
    let mss = match &shared_bytes {
        Some(arc) => MediaSourceStream::new(
            Box::new(SharedBytesSource {
                data: arc.clone(),
                pos: 0,
            }),
            Default::default(),
        ),
        None => MediaSourceStream::new(Box::new(some!(stream_file)), Default::default()),
    };

    let mut hint = Hint::new();
    if let Some(ref ext) = hint_ext {
        hint.with_extension(ext);
    }

    let probed = some!(
        symphonia::default::get_probe()
            .format(
                &hint,
                mss,
                &FormatOptions {
                    enable_gapless: true,
                    ..Default::default()
                },
                &MetadataOptions::default(),
            )
            .ok()
    );
    let t_probe = t0.elapsed();
    checkpoint(0.1)?;

    let mut format = probed.format;

    let audio_tracks: Vec<(u32, CodecParameters)> = format
        .tracks()
        .iter()
        .filter(|t| {
            t.codec_params.codec != symphonia::core::codecs::CODEC_TYPE_NULL
                && (t.codec_params.sample_rate.is_some() || t.codec_params.channels.is_some())
        })
        .map(|t| (t.id, t.codec_params.clone()))
        .collect();

    if audio_tracks.is_empty() {
        return Ok(None);
    }

    let chosen_idx = track_idx.unwrap_or(0);
    let (track_id, codec_params) = some!(audio_tracks.get(chosen_idx)).clone();
    let src_sr = some!(codec_params.sample_rate);
    if src_sr == 0 || target_sr == 0 {
        return Ok(None);
    }

    let codec_registry = symphonia::default::get_codecs();
    let _probe_dec = some!(
        codec_registry
            .make(&codec_params, &DecoderOptions::default())
            .ok()
    );

    // Fast path for ISO BMFF (.m4a / .mp4) with AAC-LC when file bytes are in RAM
    if let Some(raw_bytes) = shared_bytes.as_deref().map(Vec::as_slice) {
        if codec_params.codec == CODEC_TYPE_AAC {
            if let Some(mp4_idx) = index_mp4_track_fast(raw_bytes, chosen_idx) {
                let t_idx = t0.elapsed();
                checkpoint(0.12)?;
                let ctl = ParCtl::default();
                let fast = run_parallel(hooks, &ctl, 0.12, || {
                    decode_mp4_aac_parallel(
                        raw_bytes,
                        track_id,
                        &codec_params,
                        &mp4_idx,
                        src_sr,
                        target_sr,
                        &ctl,
                    )
                });
                if ctl.cancelled() {
                    return Err(DecodeStopped);
                }
                if let Some(out) = fast {
                    if dbg {
                        let t_end = t0.elapsed();
                        eprintln!(
                            "[guzz-decode] fast-mp4 io={:.3}s probe={:.3}s idx={:.4}s dec+resamp={:.3}s total={:.3}s pkts={}",
                            t_io.as_secs_f64(),
                            (t_probe - t_io).as_secs_f64(),
                            (t_idx - t_probe).as_secs_f64(),
                            (t_end - t_idx).as_secs_f64(),
                            t_end.as_secs_f64(),
                            mp4_idx.samples.len()
                        );
                    }
                    if let Some(h) = hooks {
                        h.on_progress(1.0);
                    }
                    return Ok(Some(out));
                }
            }
        }
    }

    // Generic Symphonia demux + parallel decode fallback (MP3, FLAC, WAV, OGG, ALAC, short files)
    let mut packets: Vec<Packet> = Vec::new();
    let mut demuxed = 0usize;
    loop {
        // Tách gói chạy trên luồng gọi: hỏi dừng thưa (mỗi 4096 gói) để bài dài vẫn Dừng được giữa chừng.
        demuxed += 1;
        if demuxed % 4096 == 0 {
            if let Some(h) = hooks {
                if h.should_stop() {
                    return Err(DecodeStopped);
                }
            }
        }
        match format.next_packet() {
            Ok(pkt) => {
                if pkt.track_id() == track_id {
                    packets.push(pkt);
                }
            }
            Err(SymphoniaError::IoError(ref e))
                if e.kind() == std::io::ErrorKind::UnexpectedEof =>
            {
                break;
            }
            Err(SymphoniaError::ResetRequired) => return Ok(None),
            Err(_) => return Ok(None),
        }
    }
    let t_demux = t0.elapsed();

    // Các gói đã chép dữ liệu nén ra riêng: thả bộ tách gói (giữ một Arc của tệp) và bản tệp trong RAM trước khi giải mã
    // song song.
    drop(format);
    drop(shared_bytes);

    if packets.is_empty() {
        return Ok(None);
    }
    checkpoint(0.25)?;

    let warm = warm_packets_for_codec(codec_params.codec);
    let ctl = ParCtl::default();
    let out = run_parallel(hooks, &ctl, 0.25, || {
        decode_and_resample_two_pass(&packets, &codec_params, src_sr, target_sr, warm, &ctl)
    });
    if ctl.cancelled() {
        return Err(DecodeStopped);
    }
    if dbg {
        let t_end = t0.elapsed();
        eprintln!(
            "[guzz-decode] generic io={:.3}s probe={:.3}s demux={:.3}s dec+resamp={:.3}s total={:.3}s pkts={}",
            t_io.as_secs_f64(),
            (t_probe - t_io).as_secs_f64(),
            (t_demux - t_probe).as_secs_f64(),
            (t_end - t_demux).as_secs_f64(),
            t_end.as_secs_f64(),
            packets.len()
        );
    }
    if out.is_some() {
        if let Some(h) = hooks {
            h.on_progress(1.0);
        }
    }
    Ok(out)
}

struct SharedBytesSource {
    data: std::sync::Arc<Vec<u8>>,
    pos: usize,
}

impl std::io::Read for SharedBytesSource {
    fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
        if self.pos >= self.data.len() {
            return Ok(0);
        }
        let avail = &self.data[self.pos..];
        let n = avail.len().min(buf.len());
        buf[..n].copy_from_slice(&avail[..n]);
        self.pos += n;
        Ok(n)
    }
}

impl std::io::Seek for SharedBytesSource {
    fn seek(&mut self, pos: std::io::SeekFrom) -> std::io::Result<u64> {
        let new_pos: i64 = match pos {
            std::io::SeekFrom::Start(p) => p as i64,
            std::io::SeekFrom::End(d) => (self.data.len() as i64) + d,
            std::io::SeekFrom::Current(d) => (self.pos as i64) + d,
        };
        if new_pos < 0 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidInput,
                "negative seek",
            ));
        }
        self.pos = (new_pos as usize).min(self.data.len());
        Ok(self.pos as u64)
    }
}

impl symphonia::core::io::MediaSource for SharedBytesSource {
    fn is_seekable(&self) -> bool {
        true
    }
    fn byte_len(&self) -> Option<u64> {
        Some(self.data.len() as u64)
    }
}

fn decode_and_resample_two_pass(
    packets: &[Packet],
    codec_params: &CodecParameters,
    src_sr: u32,
    target_sr: u32,
    warm: usize,
    ctl: &ParCtl,
) -> Option<Vec<f32>> {
    let n_pkts = packets.len();
    let hw = rayon::current_num_threads().max(1);
    let n_chunks = if n_pkts >= 128 { (hw * 2).min(n_pkts / 32).max(1) } else { 1 };
    let pkts_per_chunk = n_pkts.div_ceil(n_chunks);
    ctl.decode_total.store(n_chunks, Ordering::Relaxed);

    let decoded_chunks: Option<Vec<Vec<f32>>> = (0..n_chunks)
        .into_par_iter()
        .map(|ci| {
            if ctl.cancelled() {
                return None;
            }
            let p_start = ci * pkts_per_chunk;
            if p_start >= n_pkts {
                return Some(Vec::new());
            }
            let p_end = (p_start + pkts_per_chunk).min(n_pkts);
            let warm_start = p_start.saturating_sub(warm);
            let mut dec = symphonia::default::get_codecs()
                .make(codec_params, &DecoderOptions::default())
                .ok()?;
            for pi in warm_start..p_start {
                let _ = dec.decode(&packets[pi]);
            }
            let mut out = Vec::with_capacity((p_end - p_start) * 1024);
            for pi in p_start..p_end {
                if ctl.cancelled() {
                    return None;
                }
                let pkt = &packets[pi];
                match dec.decode(pkt) {
                    Ok(buf) => {
                        append_mono_f32(
                            buf,
                            pkt.trim_start() as usize,
                            pkt.trim_end() as usize,
                            &mut out,
                        );
                    }
                    Err(SymphoniaError::DecodeError(_)) => {}
                    Err(_) => return None,
                }
            }
            ctl.decode_done.fetch_add(1, Ordering::Relaxed);
            Some(out)
        })
        .collect();

    let parts = decoded_chunks?;
    let total_src: usize = parts.iter().map(|v| v.len()).sum();
    if total_src == 0 {
        return None;
    }
    let mut mono = Vec::with_capacity(total_src);
    for p in parts {
        mono.extend_from_slice(&p);
    }

    if src_sr == target_sr {
        return Some(mono);
    }

    let total_out = (((total_src as u64) * (target_sr as u64) + (src_sr as u64 / 2))
        / (src_sr as u64)) as usize;
    let is_exact_decim = src_sr % target_sr == 0;
    let out_chunks = (hw * 2).min(total_out.div_ceil(32_768)).max(1);
    let step_out = total_out.div_ceil(out_chunks);
    ctl.resample_total.store(out_chunks, Ordering::Relaxed);

    let resampled_parts: Vec<Vec<f32>> = if is_exact_decim {
        let ratio = (src_sr / target_sr) as usize;
        let kernel = build_decimation_kernel(ratio);
        (0..out_chunks)
            .into_par_iter()
            .map(|ci| {
                // Dừng: bỏ các phần chưa làm; kết quả dở bị bỏ ở dưới.
                if ctl.cancelled() {
                    return Vec::new();
                }
                let a = ci * step_out;
                let b = (a + step_out).min(total_out);
                let r = resample_segment_decimate(&mono, 0, total_src as isize, ratio, &kernel, a, b);
                ctl.resample_done.fetch_add(1, Ordering::Relaxed);
                r
            })
            .collect()
    } else {
        let table = PolyphaseTable::new(src_sr, target_sr);
        (0..out_chunks)
            .into_par_iter()
            .map(|ci| {
                if ctl.cancelled() {
                    return Vec::new();
                }
                let a = ci * step_out;
                let b = (a + step_out).min(total_out);
                let r = resample_segment_poly(&mono, 0, total_src as isize, src_sr, target_sr, &table, a, b);
                ctl.resample_done.fetch_add(1, Ordering::Relaxed);
                r
            })
            .collect()
    };
    if ctl.cancelled() {
        return None;
    }

    let mut result = Vec::with_capacity(total_out);
    for part in resampled_parts {
        result.extend_from_slice(&part);
    }
    Some(result)
}
