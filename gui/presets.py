"""
presets.py
Bon bo tham so xu ly am thanh dung san, khop voi Nhom 3 (GUI): ngoi gan
giang vien (mic bat truc tiep giong noi), ngoi gan loa (giong bi thu lai
qua loa, thuong co tieng re/vo am), giang vien di lai (dung giua lop roi
chay ra chay vao laptop, am luong len xuong theo khoang cach), va phong co loa
nhieu huong (tieng loa ro, on la tieng lam ram cua sinh vien). Day la diem
khoi dau hop ly, nen nghe thu roi chinh lai o phan Tuy chinh trong app.

noise_sample_sec = do dai cua so (giay) de uoc luong san tieng on. Ngoi gan
loa thi tieng re kha deu, de cua so dai hon cho san tieng on on dinh, do bi
hut mat phu am cua giang vien.

level_window_sec = cua so (giay) cho buoc can bang am luong theo thoi
gian, 0 = tat. Chi preset giang vien di lai bat buoc nay. Preset do con:
  - ha prop_decrease: doan giang vien dung xa von da nho va nhieu vang phong,
    giam on manh qua se an mat giong;
  - tang silence_thresh_offset va min_silence_len: cat it hon, vi luc giang
    vien vua di vua noi nho hoac dung lai go may thi van la bai giang;
  - noise_sample_sec ngan hon: san tieng on doi theo cho giang vien dung.

transient_clamp_db = tieng dong to hon muc thuong qua so dB nay thi bi ghim
lai (audio_processing.suppress_transients), 0 = tat. Chi preset loa nhieu huong bat.
Preset do khac ngoi gan giang vien o ba cho, deu da thu tren ban ghi that tron
tieng lam ram + tieng go ban / ho / ngay gia lap:
  - ghim 15 dB: o dau ra cuoi, tieng go ban (dinh to hon dinh giong 20 dB) nho
    hon 6,5 dB, tieng ho 6 dB, mot tieng ngay le 3 dB; tren ban ghi lop hoc that
    64 phut chi cham 3,4 s giong noi, sau nhat 7 dB. Chuoi tieng ngay deu deu to
    hon giong 12 dB thi KHONG ghim duoc: muc do nam trong bien do to nho tu nhien
    cua giong noi, ha nguong la ghim ca giong;
  - noise_sample_sec 3: tieng lam ram deu, cua so dai cho san on dung yen thay vi
    chay theo tung tieng cua giang vien. Nhinh hon 2 giay o ca hai mat: giu giong
    tot hon va bot lam ram luc nghi hon;
  - bandpass_low 120: cat tieng u / thinh thich cua loa phong, ban ghe va phan
    tram nhat cua tieng ngay; phan de nghe ra chu nam tren 300 Hz.
  Giu prop_decrease 0.85: lam ram cung la giong nguoi, giam on manh hon (0.9 -
  0.95) chi bot them 1-3 dB lam ram luc nghi ma meo giong giang vien nhieu hon.
"""

PRESET_FIELDS = (
    "target_dbfs",
    "silence_thresh_offset",
    "min_silence_len",
    "keep_silence",
    "noise_sample_sec",
    "bandpass_low",
    "bandpass_high",
    "prop_decrease",
    "level_window_sec",
    "transient_clamp_db",
)

NEAR_LECTURER = {
    "target_dbfs": -16.0,
    "silence_thresh_offset": 16,
    "min_silence_len": 700,
    "keep_silence": 300,
    "noise_sample_sec": 2.0,
    "bandpass_low": 80,
    "bandpass_high": 8000,
    "prop_decrease": 0.85,
    "level_window_sec": 0.0,
    "transient_clamp_db": 0.0,
}

NEAR_SPEAKER = {
    "target_dbfs": -18.0,
    "silence_thresh_offset": 14,
    "min_silence_len": 700,
    "keep_silence": 250,
    "noise_sample_sec": 3.0,
    "bandpass_low": 80,
    "bandpass_high": 6000,
    "prop_decrease": 0.92,
    "level_window_sec": 0.0,
    "transient_clamp_db": 0.0,
}

MOVING_LECTURER = {
    "target_dbfs": -16.0,
    "silence_thresh_offset": 20,
    "min_silence_len": 1000,
    "keep_silence": 400,
    "noise_sample_sec": 1.5,
    "bandpass_low": 80,
    "bandpass_high": 7000,
    "prop_decrease": 0.8,
    "level_window_sec": 3.0,
    "transient_clamp_db": 0.0,
}

SPEAKERS_AROUND = {
    "target_dbfs": -16.0,
    "silence_thresh_offset": 16,
    "min_silence_len": 700,
    "keep_silence": 300,
    "noise_sample_sec": 3.0,
    "bandpass_low": 120,
    "bandpass_high": 8000,
    "prop_decrease": 0.85,
    "level_window_sec": 0.0,
    "transient_clamp_db": 15.0,
}

PRESETS = {
    "near_lecturer": NEAR_LECTURER,
    "near_speaker": NEAR_SPEAKER,
    "moving_lecturer": MOVING_LECTURER,
    "speakers_around": SPEAKERS_AROUND,
}

# Ten preset -> khoa i18n, theo thu tu hien tren GUI.
PRESET_LABELS = {
    "near_lecturer": "audio_preset_near_lecturer",
    "near_speaker": "audio_preset_near_speaker",
    "moving_lecturer": "audio_preset_moving",
    "speakers_around": "audio_preset_speakers_around",
    "custom": "audio_preset_custom",
}


def values_from_config(cfg) -> dict:
    """Cac truong preset lay tu mot Config (config.py)."""
    return {
        "target_dbfs": cfg.target_dbfs,
        "silence_thresh_offset": cfg.silence_thresh_offset,
        "min_silence_len": cfg.min_silence_len,
        "keep_silence": cfg.keep_silence,
        "noise_sample_sec": cfg.noise_sample_sec,
        "bandpass_low": cfg.bandpass_low,
        "bandpass_high": cfg.bandpass_high,
        "prop_decrease": cfg.prop_decrease,
        "level_window_sec": cfg.level_window_sec,
        "transient_clamp_db": cfg.transient_clamp_db,
    }


def detect_preset(current_values: dict) -> str:
    for name, preset in PRESETS.items():
        if all(current_values.get(k) == v for k, v in preset.items()):
            return name
    return "custom"
