"""
speaker.py
Moi thu lien quan toi "ai noi doan nao", chi dung thu vien chuan (chay bang Python
cua app, khong can torch).

Ba cach nhan dien (Config.diarization_method), dung chung cac khoi o day:

    pyannote : luot noi cua pyannote (ca buoi) -> lam muot, gop, dat ten
               -> cat theo tung doan audio -> ban do van ban gui kem cho Google
               -> ban chep loi co ten nguoi noi -> parse_prompt_paragraphs()
    gemini   : tu (word_info) co nhan spk_1, spk_2... cua model *-transcribe
               -> dat ten TRONG TUNG DOAN -> gop thanh doan van
    hybrid   : tu co moc thoi gian cua model *-transcribe + luot noi pyannote
               -> assign_speakers -> smooth -> dat ten -> gop thanh doan van

Thuat toan gan / lam muot / gop lay tu C:\\LecturerCleaner\\ghep_nguoi_noi.py
(do tren buoi Data Mining 84 phut: 68 luot nham -> 0), doi ten tham so thanh
tuy chon trong config. Rieng cach pyannote lam muot ngay tren cac luot noi truoc
khi gui, vi luc do chua co tu nao de gan.

Moi moc thoi gian o day tinh tren audio DA LAM SACH (da cat khoang lang); chi
luc in ra moi doi ve moc file goc qua TimeMap (audio_processing.py).
"""

from __future__ import annotations

import bisect
import json
import re
from collections import defaultdict
from dataclasses import dataclass

UNKNOWN_SPEAKER = "?"


@dataclass
class SpeakerTurn:
    start: float
    end: float
    speaker: str


@dataclass
class Span:
    """Mot tu (hoac mot nhom tu da gop) co moc thoi gian."""
    start: float
    end: float
    content: str
    speaker: str | None = None
    review: bool = False


@dataclass
class Paragraph:
    """Mot doan van trong ban chep loi cuoi cung. timestamp: giay tren file GOC, hoac None."""
    content: str
    speaker: str | None = None
    timestamp: float | None = None
    review: bool = False


# --------------------------------------------------------------------------
#  LUOT NOI (ket qua pyannote)
# --------------------------------------------------------------------------

def load_speaker_turns(json_path: str) -> list[SpeakerTurn]:
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    items = [SpeakerTurn(float(d["bat_dau"]), float(d["ket_thuc"]), str(d["nguoi_noi"]))
             for d in data.get("doan") or []]
    items.sort(key=lambda l: l.start)
    return items


def remap_timestamps(items: list[SpeakerTurn], fn) -> list[SpeakerTurn]:
    """Doi moc moi luot qua ham (vd TimeMap.to_clean). Luot bi cat mat het thi bo."""
    result = []
    for l in items:
        a, b = fn(l.start), fn(l.end)
        if b - a > 1e-3:
            result.append(SpeakerTurn(a, b, l.speaker))
    return result


def find_main_speaker(items: list) -> str | None:
    """Nguoi noi lau nhat. `items` la list[SpeakerTurn] (nen dung) hoac list[Span]."""
    total_time = defaultdict(float)
    for x in items:
        if x.speaker is not None:
            total_time[x.speaker] += x.end - x.start
    return max(total_time, key=total_time.get) if total_time else None


def _blocks(items: list) -> list[tuple[int, int]]:
    """Chia ds thanh cac khoang [dau, cuoi] lien tiep cung nguoi noi."""
    results = []
    i = 0
    while i < len(items):
        j = i
        while j + 1 < len(items) and items[j + 1].speaker == items[i].speaker:
            j += 1
        results.append((i, j))
        i = j + 1
    return results


def _sandwich_rule(items: list, sandwich_max: float, sandwich_gap: float) -> int:
    """
    Quy tac 1: khoi ngan (< sandwich_max) kep giua CUNG mot nguoi, hai ben nghi
    khong qua sandwich_gap -> tra ve nguoi do. Lap den khi khong con khoi kep nao.
    """
    num_changed = 0
    changed_any = True
    while changed_any:
        changed_any = False
        block = _blocks(items)
        k = 1
        while k < len(block) - 1:
            (a, b), (_, pb), (na, _) = block[k], block[k - 1], block[k + 1]
            prev, after = items[pb], items[na]
            if (prev.speaker == after.speaker
                    and items[b].end - items[a].start < sandwich_max
                    and items[a].start - prev.end <= sandwich_gap
                    and after.start - items[b].end <= sandwich_gap):
                for x in range(a, b + 1):
                    items[x].speaker = prev.speaker
                num_changed += b - a + 1
                changed_any = True
                k += 2  # khoi ke tiep da nhap vao khoi truoc, tinh lai o vong sau
            else:
                k += 1
    return num_changed


def _density_rule(items: list, turns: list[SpeakerTurn], window: float, min_sec: float) -> int:
    """
    Quy tac 2: phan tu cua nguoi phu ma trong +-window, pyannote nghe nhung nguoi
    phu noi tong cong < min_sec -> tra ve nguoi noi chinh. Do bang thoi gian
    noi cua pyannote (turns goc), KHONG bang thoi luong cac tu da go.
    """
    primary = find_main_speaker(turns)
    if primary is None:
        return 0
    minor_turns = [l for l in turns if l.speaker != primary]  # da sap theo bat_dau
    starts = [l.start for l in minor_turns]
    cumsum = [0.0]
    for l in minor_turns:
        cumsum.append(cumsum[-1] + l.end - l.start)
    to_change = []
    for c in items:
        if c.speaker is None or c.speaker == primary:
            continue
        lo = bisect.bisect_left(starts, c.start - window)
        hi = bisect.bisect_right(starts, c.end + window)
        if cumsum[hi] - cumsum[lo] < min_sec:
            to_change.append(c)
    for c in to_change:
        c.speaker = primary
        if hasattr(c, "review"):
            c.review = False
    return len(to_change)


def smooth(items: list, turns: list[SpeakerTurn], sandwich_max: float = 3.0, sandwich_gap: float = 1.0,
           window: float = 60.0, min_sec: float = 15.0, prefer_primary: bool = True) -> int:
    """
    Sua nhan nguoi noi goc (truoc khi dat ten) theo hai quy tac. `items` la list[Span]
    (cach ket_hop) hoac chinh list[SpeakerTurn] (cach pyannote, luc do turns la ban
    sao cua luot goc). Quy tac 2 chi chay khi prefer_primary. Tra ve so phan tu da doi.
    """
    num_changed = _sandwich_rule(items, sandwich_max, sandwich_gap)
    if prefer_primary and min_sec > 0:
        num_changed += _density_rule(items, turns, window, min_sec)
    return num_changed


def merge_turns(items: list[SpeakerTurn], max_gap: float) -> list[SpeakerTurn]:
    """Gop hai luot lien nhau cua cung mot nguoi cach nhau khong qua max_gap giay."""
    result: list[SpeakerTurn] = []
    for l in items:
        if result and result[-1].speaker == l.speaker and l.start - result[-1].end <= max_gap:
            result[-1].end = max(result[-1].end, l.end)
        else:
            result.append(SpeakerTurn(l.start, l.end, l.speaker))
    return result


def process_turns(raw_turns: list[SpeakerTurn], cfg) -> tuple[list[SpeakerTurn], int]:
    """Cach pyannote: lam muot (neu bat) roi gop luot. Tra ve (luot moi, so luot da doi nhan)."""
    items = [SpeakerTurn(l.start, l.end, l.speaker) for l in raw_turns]
    num_changed = 0
    if cfg.diarization_smooth:
        num_changed = smooth(items, raw_turns, cfg.diarization_sandwich_max_sec, cfg.diarization_sandwich_gap_sec,
                             cfg.diarization_density_window_sec, cfg.diarization_density_min_sec,
                             prefer_primary=cfg.diarization_label_main)
    return merge_turns(items, cfg.diarization_merge_gap_sec), num_changed


# --------------------------------------------------------------------------
#  DAT TEN
# --------------------------------------------------------------------------

def build_name_map(items: list, cfg, primary: str | None = None) -> dict[str, str]:
    """
    Nhan goc (SPEAKER_00, spk_1...) -> ten de doc. `chinh` (nguoi noi lau nhat
    theo pyannote) la ten_nguoi_chinh; khong truyen thi tinh tren chinh ds.
    Nhung nguoi con lai danh so theo thu tu xuat hien.
    """
    order = []
    for x in sorted(items, key=lambda x: x.start):
        if x.speaker is not None and x.speaker not in order:
            order.append(x.speaker)
    name_map = {}
    if cfg.diarization_label_main and order:
        if primary not in order:
            primary = find_main_speaker(items)
        name_map[primary] = cfg.diarization_main_label
        for i, n in enumerate((n for n in order if n != primary), 1):
            name_map[n] = f"{cfg.diarization_other_label} {i}"
    else:
        for i, n in enumerate(order, 1):
            name_map[n] = f"{cfg.diarization_generic_label} {i}"
    return name_map


def minutes_per_speaker(items: list, name_map: dict[str, str]) -> dict[str, float]:
    total_time = defaultdict(float)
    for x in items:
        total_time[name_map.get(x.speaker, UNKNOWN_SPEAKER)] += x.end - x.start
    return {k: round(v / 60, 1) for k, v in sorted(total_time.items(), key=lambda kv: kv[1], reverse=True)}


# --------------------------------------------------------------------------
#  BAN DO NGUOI NOI GUI CHO GOOGLE (cach pyannote)
# --------------------------------------------------------------------------

def split_turns_by_chunk(items: list[SpeakerTurn], start: float, end: float,
                         min_sec: float = 0.3) -> list[SpeakerTurn]:
    """
    Cac luot nam trong [bat_dau, ket_thuc), moc tinh lai tu dau doan. Bo manh ngan
    hon min_sec giay: in ra "01:21.0 - 01:21.0" chi lam model roi them.
    """
    result = []
    for l in items:
        a, b = max(l.start, start), min(l.end, end)
        if b - a >= min_sec:
            result.append(SpeakerTurn(round(a - start, 2), round(b - start, 2), l.speaker))
    return result


def _mm_ss(sec: float) -> str:
    sec = max(0.0, sec)
    return f"{int(sec // 60):02d}:{sec % 60:04.1f}"


def speaker_map_text(chunk_turns: list[SpeakerTurn], name_map: dict[str, str]) -> str:
    """Noi dung file ban do gui cho Google (tieng Anh, ten nguoi noi giu nguyen)."""
    lines = ["SPEAKER MAP",
             "Times are mm:ss.s measured from the start of this audio clip.",
             ""]
    if not chunk_turns:
        lines.append("(the diarization tool found no speech in this clip)")
    for l in chunk_turns:
        lines.append(f"{_mm_ss(l.start)} - {_mm_ss(l.end)}  {name_map.get(l.speaker, UNKNOWN_SPEAKER)}")
    return "\n".join(lines) + "\n"


def speakers_in_chunk(chunk_turns: list[SpeakerTurn], name_map: dict[str, str]) -> list[str]:
    """Ten cac nguoi noi xuat hien trong doan, nguoi noi lau nhat truoc."""
    return list(minutes_per_speaker(chunk_turns, name_map).keys()) if chunk_turns else []


# --------------------------------------------------------------------------
#  DOC BAN GO CHU CUA MODEL DA NANG (cach pyannote)
# --------------------------------------------------------------------------

_LEADING_TIMESTAMP = re.compile(r"^\s*[\[(]\s*(?:(\d{1,2}):)?(\d{1,3}):(\d{2})(?:[.,]\d+)?\s*[\])]\s*")


def _split_speaker(lines: str, names: dict[str, str]) -> tuple[str | None, str]:
    """'**Giảng viên:** abc' -> ('Giảng viên', 'abc') neu ten nam trong names (khoa viet thuong)."""
    m = re.match(r"^\s*\**\s*([^:\n]{1,40}?)\s*\**\s*:\s*\**\s*", lines)
    if m:
        name = names.get(m.group(1).strip().strip("*").strip().lower())
        if name:
            return name, lines[m.end():].strip()
    return None, lines.strip()


def parse_prompt_paragraphs(text: str, names: list[str], chunk_start: float,
                            to_original) -> list[Paragraph]:
    """
    Tach ban go chu co ten nguoi noi thanh cac Paragraph, moi dong khong rong la mot
    doan. Moc "[mm:ss]" dau dong (tinh tu dau doan audio) doi thanh moc file goc:
    to_original(chunk_start + moc). Dong khong ghi ten thi thuoc nguoi noi dong
    truoc; dong chi co "Ten:" thi ten (va moc) ap cho dong ke tiep.
    Chi nhan ten nam trong names, de "Ví dụ: ..." khong bi coi la nguoi noi.
    """
    lookup = {t.lower(): t for t in names}
    result: list[Paragraph] = []
    speaker_name = None
    pending_ts = None
    for lines in text.splitlines():
        if not lines.strip():
            continue
        timestamp = None
        m = _LEADING_TIMESTAMP.match(lines)
        if m:
            sec = int(m.group(1) or 0) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            timestamp = to_original(chunk_start + sec)
            lines = lines[m.end():]
        name, content = _split_speaker(lines, lookup)
        if name is not None:
            speaker_name = name
        if timestamp is None:
            timestamp = pending_ts
        pending_ts = None
        if not content:
            pending_ts = timestamp
            continue
        result.append(Paragraph(content, speaker_name, timestamp))
    return result


# --------------------------------------------------------------------------
#  TU CO MOC THOI GIAN (cach gemini va ket_hop)
# --------------------------------------------------------------------------

def words_to_spans(words: list[dict], offset: float = 0.0) -> list[Span]:
    """word_info (google_ai.extract_words) -> Span, cong them offset (moc dau doan tren audio da cat)."""
    return [Span(t["bat_dau"] + offset, t["ket_thuc"] + offset, t["tu"], t.get("nguoi_noi"))
            for t in words]


def assign_speakers(spans: list[Span], turns: list[SpeakerTurn], near_gap: float = 1.0,
                    review_threshold: float = 0.4, review_min_sec: float = 1.5) -> list[Span]:
    """
    Moi cau (tu) thuoc ve nguoi noi co THOI GIAN TRUNG nhieu nhat voi no. Khong
    trung ai thi lay luot gan nhat trong near_gap giay, van khong co thi None.
    Cau dai tu review_min_sec giay ma nguoi thu hai chiem >= review_threshold
    duoc danh dau review. Sua truc tiep va tra lai spans.
    """
    # Luot noi "exclusive" cua pyannote khong chong lan, nen ket_thuc cung tang dan.
    ends = [l.end for l in turns]
    for c in spans:
        overlap = defaultdict(float)
        i = bisect.bisect_right(ends, c.start)
        j = i
        while j < len(turns) and turns[j].start < c.end:
            l = turns[j]
            overlap_len = min(c.end, l.end) - max(c.start, l.start)
            if overlap_len > 0:
                overlap[l.speaker] += overlap_len
            j += 1

        if overlap:
            ranked = sorted(overlap.items(), key=lambda kv: kv[1], reverse=True)
            c.speaker = ranked[0][0]
            span_len = max(c.end - c.start, 1e-6)
            c.review = (len(ranked) > 1 and span_len >= review_min_sec
                        and ranked[1][1] / span_len >= review_threshold)
            continue

        nearest, distance = None, near_gap
        for k in (i - 1, i):
            if 0 <= k < len(turns):
                l = turns[k]
                kc = max(l.start - c.end, c.start - l.end, 0.0)
                if kc <= distance:
                    nearest, distance = l.speaker, kc
        c.speaker = nearest
    return spans


_SPACE_BEFORE_PUNCT = re.compile(r"\s+([,.;:!?%…)\]}])")
_SPACE_AFTER_OPEN = re.compile(r"([(\[{])\s+")


def join_words(a: str, b: str) -> str:
    s = f"{a} {b}" if a else b
    return _SPACE_AFTER_OPEN.sub(r"\1", _SPACE_BEFORE_PUNCT.sub(r"\1", s))


def merge_spans(spans: list[Span], max_seconds: float = 60.0, silence_gap_sec: float = 3.0) -> list[Span]:
    """Gop cac cau (tu) lien nhau cua cung mot nguoi thanh mot doan."""
    results: list[Span] = []
    for c in spans:
        prev = results[-1] if results else None
        if (prev is not None
                and prev.speaker == c.speaker
                and c.start - prev.end <= silence_gap_sec
                and (max_seconds <= 0 or c.end - prev.start <= max_seconds)):
            prev.end = max(prev.end, c.end)
            prev.content = join_words(prev.content, c.content)
            prev.review = prev.review or c.review
        else:
            results.append(Span(c.start, c.end, join_words("", c.content), c.speaker, c.review))
    return results


def rename_speakers(items: list, name_map: dict[str, str]):
    for x in items:
        x.speaker = name_map.get(x.speaker, UNKNOWN_SPEAKER) if x.speaker is not None else UNKNOWN_SPEAKER


def spans_to_paragraphs(spans: list[Span], to_original) -> list[Paragraph]:
    return [Paragraph(c.content, c.speaker, to_original(c.start), c.review) for c in spans]


# --------------------------------------------------------------------------
#  IN RA
# --------------------------------------------------------------------------

def hh_mm_ss(sec: float) -> str:
    sec = int(max(0.0, sec))
    return f"{sec // 3600:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


# Cap ngoac rong o dau mau thi bo ca khoang trang phia sau, o giua thi bo khoang trang phia truoc.
_EMPTY_BRACKETS = re.compile(r"^\s*[\[(<{]\s*[\])>}]\s*|\s*[\[(<{]\s*[\])>}]")


def format_paragraph(d: Paragraph, template: str, timestamps: bool, mark_review: bool) -> str:
    """template: mau doan van, bien {time} {speaker} {text} (ten cu {moc} {nguoi} {noi_dung} van dung duoc)."""
    timestamp = hh_mm_ss(d.timestamp) if timestamps and d.timestamp is not None else ""
    content = ("[?] " if mark_review and d.review else "") + d.content
    if not d.speaker:
        return f"[{timestamp}] {content}" if timestamp else content
    s = template.format(time=timestamp, speaker=d.speaker, text=content,
                        moc=timestamp, nguoi=d.speaker, noi_dung=content)
    if not timestamp:
        s = _EMPTY_BRACKETS.sub("", s, count=1)
    return s.strip()


# ---------------------------------------------------------------- ten cu (truoc khi doi sang tieng Anh)
KHONG_RO = UNKNOWN_SPEAKER
LuotNoi = SpeakerTurn
Cau = Span
DoanVan = Paragraph
doc_luot_noi = load_speaker_turns
doi_moc = remap_timestamps
nguoi_noi_chinh = find_main_speaker
lam_muot = smooth
gop_luot = merge_turns
xu_ly_luot_noi = process_turns
bang_ten = build_name_map
phut_theo_nguoi = minutes_per_speaker
cat_theo_doan = split_turns_by_chunk
ban_do_van_ban = speaker_map_text
ten_trong_doan = speakers_in_chunk
doc_doan_van_prompt = parse_prompt_paragraphs
tu_sang_cau = words_to_spans
gan_nguoi_noi = assign_speakers
noi_tu = join_words
gop_cau = merge_spans
doi_ten = rename_speakers
cau_sang_doan_van = spans_to_paragraphs
hien_thi_doan = format_paragraph
