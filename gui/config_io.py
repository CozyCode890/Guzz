"""
config_io.py
Doc/ghi config.txt theo tung dong van ban, giu nguyen moi comment va bo cuc
hien co (configparser ghi lai se lam mat het comment).

Lay tu GoogleAITranscribe (ban goc C:\\LecturerCleaner\\gui\\config_io.py, da sua hai cho):
  - ghi chu cuoi dong chi bat dau khi '#' / ';' dung SAU khoang trang, giong
    het cach configparser doc (inline_comment_prefixes). Ban goc cat o '#' dau
    tien, nen "vocabulary = C#, F#" bi doc thanh "C" va ghi lai thanh rac;
  - bo dau xuong dong truoc khi so khop: voi dong gia tri rong ("languages ="),
    nhom "\\s*=\\s*" nuot luon dau xuong dong va ghi lai thanh hai dong vo.
"""

from __future__ import annotations

import os
import re

_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_KEY_RE = re.compile(r"^(\s*)([^#;=\s][^=]*?)(\s*=\s*)(.*?)\s*$")
_INLINE_COMMENT = re.compile(r"\s[#;]")


def read_lines(path: str) -> list[str]:
    with open(path, "r", encoding="utf-8") as f:
        return f.readlines()


def write_lines(path: str, lines: list[str]):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def _match_key(line: str):
    return _KEY_RE.match(line.rstrip("\r\n"))


def _split_comment(after_eq: str) -> tuple[str, str]:
    """'abc  # ghi chu' -> ('abc', '# ghi chu')."""
    m = _INLINE_COMMENT.search(after_eq)
    if not m:
        return after_eq, ""
    return after_eq[:m.start()].rstrip(), after_eq[m.start() + 1:]


def _section_bounds(lines: list[str], section: str) -> tuple[int, int]:
    """Tra ve (dong_bat_dau_noi_dung, dong_ket_thuc) cua mot section, khong ke dong [SECTION]."""
    start = None
    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line)
        if m:
            if start is not None:
                return start, i
            if m.group(1).strip() == section:
                start = i + 1
    if start is None:
        raise KeyError(f"Khong thay section [{section}] trong config.txt")
    return start, len(lines)


def _new_line(m: re.Match, value) -> str:
    _, note = _split_comment(m.group(4))
    # "languages =" (gia tri rong) khong co khoang trang sau dau "=".
    new = f"{m.group(1)}{m.group(2)}{m.group(3).rstrip()} {value}".rstrip()
    if note:
        new += f"  {note}"
    return new + "\n"


def get_value(section: str, key: str, path: str) -> str | None:
    lines = read_lines(path)
    head, tail = _section_bounds(lines, section)
    for line in lines[head:tail]:
        m = _match_key(line)
        if m and m.group(2).strip() == key:
            return _split_comment(m.group(4))[0]
    return None


def set_value(section: str, key: str, value, path: str):
    """Sua gia tri mot key trong section, giu nguyen comment cuoi dong (neu co)."""
    set_values({(section, key): value}, path)


def set_values(values_by_key: dict[tuple[str, str], object], path: str):
    """
    values_by_key: {(section, key): value}. Ghi mot lan cho tat ca thay doi.
    Key chua co trong section (config.txt cu) thi them vao cuoi section; section
    chua co thi them vao cuoi file.
    """
    lines = read_lines(path)
    remaining_models = dict(values_by_key)

    current_section = None
    for i, line in enumerate(lines):
        m = _SECTION_RE.match(line)
        if m:
            current_section = m.group(1).strip()
            continue
        m = _match_key(line)
        if not m:
            continue
        pair = (current_section, m.group(2).strip())
        if pair in remaining_models:
            lines[i] = _new_line(m, remaining_models.pop(pair))

    for (section, key), value in remaining_models.items():
        try:
            head, tail = _section_bounds(lines, section)
        except KeyError:
            if lines and not lines[-1].endswith("\n"):
                lines[-1] += "\n"
            lines += ["\n", f"[{section}]\n"]
            head = tail = len(lines)
        # Chen truoc cac dong trong o cuoi section, giu khoang cach giua cac section.
        positions = tail
        while positions > head and not lines[positions - 1].strip():
            positions -= 1
        lines.insert(positions, f"{key} = {value}\n")

    write_lines(path, lines)


def delete_keys(section: str, keys, path: str):
    """Bo cac dong key trong section (vd bo khai bao han muc cua mot model). Key khong co thi bo qua."""
    keys = set(keys)
    if not keys:
        return
    lines = read_lines(path)
    try:
        head, tail = _section_bounds(lines, section)
    except KeyError:
        return
    kept = [line for line in lines[head:tail] if not ((m := _match_key(line)) and m.group(2).strip() in keys)]
    write_lines(path, lines[:head] + kept + lines[tail:])
