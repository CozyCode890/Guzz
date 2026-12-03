"""
model_ui.py
Dung chung cho cac o chon model: danh sach model goi y, mo ta khoa (het han muc,
qua tai...), dien combo va lam mo (khong cho chon) cac model dang bi khoa, ten
cac cach nhan dien nguoi noi va rang buoc model <-> cach nhan dien.
"""

from __future__ import annotations

import time

from qfluentwidgets import FluentIcon

import config
import quota
from i18n import tr

SUGGESTED_MODELS = ["gemini-3.5-transcribe", "gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.5-flash-lite"]
DIARIZATION_MODES = [(config.METHOD_PYANNOTE, "nn_mode_pyannote"), (config.METHOD_GEMINI, "nn_mode_gemini"),
                     (config.METHOD_HYBRID, "nn_mode_hybrid")]
_MODE_KEYS = dict(DIARIZATION_MODES)


def mode_name(method: str) -> str:
    return tr(_MODE_KEYS.get(method, method))


def model_kind(model: str) -> str:
    return tr("model_kind_transcribe" if config.is_transcribe_model(model) else "model_kind_general")


def constraint_hint(model: str) -> str:
    return tr("rb_transcribe" if config.is_transcribe_model(model) else "rb_general")


def known_models(cfg: config.Config | None = None, extra=()) -> list[str]:
    items = list(SUGGESTED_MODELS)
    if cfg is not None:
        items += [cfg.model, *cfg.fallback_models, *cfg.model_quotas]
    items += quota.tracker().models()
    items += list(extra)
    return list(dict.fromkeys(m.strip() for m in items if m and m.strip()))


def lock_reason_text(reason: str) -> str:
    return tr("use_reason_" + reason) if reason else ""


def describe_lock(model: str) -> str | None:
    """'khoa toi 14:00 (con 3:12:05) — het han muc trong ngay', None neu model khong bi khoa."""
    locked, until, reason, _ = quota.tracker().lock_status(model)
    if not locked:
        return None
    if until is None:
        return tr("model_locked_manual", lock_reason_text(reason))
    now = time.time()
    return tr("model_locked_until", quota.format_local_time(until, now), quota.format_countdown(until - now),
              lock_reason_text(reason))


def fill_model_combo(combo, models: list[str], selected: str, editable: bool = False):
    """
    Dien lai combo model, giu model dang chon. Model dang khoa bi mo, khong bam chon duoc.
    editable (EditableComboBox): chu cua muc chinh la ten model, danh dau khoa bang icon.
    Khong sua duoc (ComboBox): them "🔒 14:00" sau ten, ten model nam trong userData.
    """
    tracker = quota.tracker()
    if selected and selected not in models:
        models = [selected, *models]
    combo.blockSignals(True)
    combo.clear()
    for m in models:
        locked, until, _, _ = tracker.lock_status(m)
        if editable:
            combo.addItem(m, FluentIcon.CANCEL if locked else None, m)
        else:
            text = m + (f"  🔒 {quota.format_local_time(until) if until else tr('model_locked_short')}"
                        if locked else "")
            combo.addItem(text, userData=m)
        combo.setItemEnabled(combo.count() - 1, not locked)
    if editable:
        combo.setText(selected)
    else:
        i = combo.findData(selected)
        combo.setCurrentIndex(i if i is not None and i >= 0 else 0)
    combo.blockSignals(False)
