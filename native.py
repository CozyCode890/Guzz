"""
native.py
Nap module Rust `guzz_native` (tep guzz_native.pyd o goc repo) mot lan, de cac module
Python thay ham DSP bang ban Rust cung ten, cung chu ky.

Cach dung trong module (dat ngay sau dinh nghia ham Python):
    bandpass_filter = native.override("bandpass_filter", bandpass_filter)

Cach tat (chay lai ban Python thuan): dat bien moi truong GUZZ_NATIVE_DISABLE=1
(hoac FAST_ANYTHING_DISABLE=1, ten cu) truoc khi import cac module.
Khong co guzz_native.pyd, hoac nap loi (ImportError/OSError), thi cung tu dung ban Python.
"""

from __future__ import annotations

import logging
import os
import sys
from types import ModuleType

log = logging.getLogger(__name__)

_DISABLE_VARS = ("GUZZ_NATIVE_DISABLE", "FAST_ANYTHING_DISABLE")
_UNSET = object()
_module: object = _UNSET

# Ban Python goc cua moi ham da bi override (ten ham -> ham), de so sanh/kiem thu.
python_versions: dict[str, object] = {}


def disabled() -> bool:
    """True neu nguoi dung tat ban Rust qua bien moi truong."""
    return any(os.environ.get(v) for v in _DISABLE_VARS)


def load() -> ModuleType | None:
    """Module guzz_native, hoac None neu bi tat / khong nap duoc. Chi import mot lan."""
    global _module
    if disabled():
        return None
    if _module is _UNSET:
        root = os.path.dirname(os.path.abspath(__file__))
        if root not in sys.path:
            sys.path.append(root)
        try:
            import guzz_native
            _module = guzz_native
        except (ImportError, OSError) as e:
            log.debug("Khong nap duoc guzz_native, dung ban Python: %s", e)
            _module = None
    return _module  # type: ignore[return-value]


def override(name: str, fallback):
    """Ham `name` cua guzz_native neu co, khong thi `fallback` (ban Python)."""
    python_versions[name] = fallback
    mod = load()
    fn = getattr(mod, name, None) if mod is not None else None
    return fn if fn is not None else fallback
