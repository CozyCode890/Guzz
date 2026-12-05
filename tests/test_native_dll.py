"""
Nap ONNX Runtime trong guzz_native khong duoc doi duong tim DLL cua ca tien trinh: sau khi khoi
tao ORT (check_diarization_env), PATH (ca os.environ lan bien moi truong that cua tien trinh)
khong chua runtime\\diarization va SetDllDirectoryW khong bi dat. Chay trong tien trinh con de
khong de lai DLL da nap / trang thai cho cac test khac. Chi tren Windows; bo qua neu thieu
guzz_native hoac thieu runtime\\diarization\\onnxruntime.dll.
"""

import json
import os
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import native  # noqa: E402
from app_paths import NATIVE_DIARIZATION_DIR, NATIVE_EMB_MODEL, NATIVE_SEG_MODEL  # noqa: E402

CHILD = r"""
import ctypes, json, os, sys
sys.path.insert(0, sys.argv[1])
import native
mod = native.load()
err = None
try:
    mod.check_diarization_env(sys.argv[2], sys.argv[3], sys.argv[4], device="cpu", threads=1)
except Exception as e:
    err = str(e)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
buf = ctypes.create_unicode_buffer(32768)
n = k32.GetEnvironmentVariableW("PATH", buf, len(buf))
real_path = buf.value if n else ""
dbuf = ctypes.create_unicode_buffer(32768)
k32.GetDllDirectoryW(len(dbuf), dbuf)
print(json.dumps({"err": err, "py_path": os.environ.get("PATH", ""), "real_path": real_path,
                  "dll_dir": dbuf.value}))
"""


def _norm(p: str) -> str:
    return os.path.normcase(os.path.normpath(p.strip().strip('"'))) if p.strip() else ""


def _has_dir(path_value: str, target: str) -> bool:
    t = _norm(target)
    return any(_norm(p) == t for p in path_value.split(os.pathsep))


@unittest.skipUnless(sys.platform == "win32", "chi Windows")
@unittest.skipUnless(native.load() is not None, "khong nap duoc guzz_native")
@unittest.skipUnless(os.path.isfile(os.path.join(NATIVE_DIARIZATION_DIR, "onnxruntime.dll")),
                     "thieu runtime\\diarization\\onnxruntime.dll")
class NativeDllSearchPath(unittest.TestCase):

    def test_ort_init_khong_doi_path_va_dll_directory(self):
        env = dict(os.environ)
        env["PATH"] = os.pathsep.join(p for p in env.get("PATH", "").split(os.pathsep)
                                      if p and not _has_dir(p, NATIVE_DIARIZATION_DIR))
        env.pop("GUZZ_NATIVE_DISABLE", None)
        env.pop("FAST_ANYTHING_DISABLE", None)
        proc = subprocess.run(
            [sys.executable, "-c", CHILD, ROOT, NATIVE_DIARIZATION_DIR, NATIVE_SEG_MODEL, NATIVE_EMB_MODEL],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, cwd=ROOT,
            timeout=300,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        out = json.loads(proc.stdout.strip().splitlines()[-1])
        # Loi nap onnxruntime.dll nghia la cach nap san DLL khong du; loi model / thiet bi thi khong lien quan.
        if out["err"]:
            self.assertNotIn("onnxruntime.dll", out["err"], out["err"])
            self.assertNotIn("Không nạp được", out["err"], out["err"])
        self.assertFalse(_has_dir(out["py_path"], NATIVE_DIARIZATION_DIR), out["py_path"])
        self.assertFalse(_has_dir(out["real_path"], NATIVE_DIARIZATION_DIR), out["real_path"])
        self.assertFalse(_has_dir(out["dll_dir"], NATIVE_DIARIZATION_DIR), out["dll_dir"])


if __name__ == "__main__":
    unittest.main()
