"""Engine tach nguoi noi native (guzz_native) gia lap: khong can .pyd that, khong can model."""

import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import diarization  # noqa: E402
from google_ai import Stopped  # noqa: E402

RESULT = {"model": "native", "device": "cpu", "thoi_luong_giay": 12.5, "num_speakers": 2,
          "doan": [{"bat_dau": 0.5, "ket_thuc": 4.0, "nguoi_noi": "SPEAKER_00"},
                   {"bat_dau": 4.2, "ket_thuc": 9.8, "nguoi_noi": "SPEAKER_01"}]}


def fake_native(diarize=None, check=None):
    """Module guzz_native gia: ghi lai tham so moi lan goi."""
    mod = types.ModuleType("guzz_native")
    mod.calls = []

    def diarize_file(audio_path, runtime_dir, seg_model, emb_model, **kwargs):
        mod.calls.append(("diarize_file", (audio_path, runtime_dir, seg_model, emb_model), kwargs))
        if diarize is not None:
            return diarize(**kwargs)
        return json.dumps(RESULT, ensure_ascii=False)

    def check_diarization_env(runtime_dir, seg_model, emb_model, **kwargs):
        mod.calls.append(("check_diarization_env", (runtime_dir, seg_model, emb_model), kwargs))
        if check is not None:
            return check(**kwargs)
        return json.dumps({"ok": True, "ort_version": "1.22", "thiet_bi": "cpu", "gpu": None,
                           "seg_model": seg_model, "emb_model": emb_model})

    mod.diarize_file = diarize_file
    mod.check_diarization_env = check_diarization_env
    return mod


class NativeTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.runtime = os.path.join(root, "runtime", "diarization")
        os.makedirs(os.path.join(self.runtime, "models"))
        self.seg = os.path.join(self.runtime, "models", "segmentation-3.0.onnx")
        self.emb = os.path.join(self.runtime, "models", "campplus_zh_en_advanced.onnx")
        for p in (os.path.join(self.runtime, "onnxruntime.dll"), self.seg, self.emb):
            with open(p, "wb") as f:
                f.write(b"x")
        for name, value in (("NATIVE_DIARIZATION_DIR", self.runtime), ("NATIVE_SEG_MODEL", self.seg),
                            ("NATIVE_EMB_MODEL", self.emb)):
            patcher = mock.patch.object(diarization, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.wav = os.path.join(root, "a.wav")
        self.json_out = os.path.join(root, "nguoi_noi.json")
        self.cfg = config.Config(diarization_enabled=True)

    def use_module(self, mod):
        patcher = mock.patch.dict(sys.modules, {"guzz_native": mod})
        patcher.start()
        self.addCleanup(patcher.stop)
        return mod


class TestNativeRun(NativeTestCase):
    def test_native_is_the_default_engine(self):
        self.assertEqual(config.Config().diarization_engine, config.ENGINE_NATIVE)
        self.assertTrue(diarization.is_native(self.cfg))

    def test_writes_json_from_native(self):
        mod = self.use_module(fake_native())
        diarization.run_diarization(self.cfg, self.wav, self.json_out)
        with open(self.json_out, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data, RESULT)
        self.assertEqual(data["doan"][0], {"bat_dau": 0.5, "ket_thuc": 4.0, "nguoi_noi": "SPEAKER_00"})
        self.assertFalse(os.path.exists(self.json_out + ".tmp"))
        name, args, _ = mod.calls[0]
        self.assertEqual(name, "diarize_file")
        self.assertEqual(args, (self.wav, self.runtime, self.seg, self.emb))

    def test_maps_parameters(self):
        mod = self.use_module(fake_native())
        stop, progress = (lambda: False), (lambda fraction, step: None)
        self.cfg.diarization_cluster_threshold = 0.65
        self.cfg.diarization_min_speakers, self.cfg.diarization_max_speakers = 2, 5
        for device, expected in (("auto", "auto"), ("cuda", "gpu"), ("gpu", "gpu"), ("cpu", "cpu")):
            self.cfg.diarization_device = device
            diarization.run_diarization(self.cfg, self.wav, self.json_out, should_stop=stop, on_progress=progress)
            kwargs = mod.calls[-1][2]
            self.assertEqual(kwargs["device"], expected)
        self.assertEqual(kwargs["threshold"], 0.65)
        self.assertEqual((kwargs["num_speakers"], kwargs["min_speakers"], kwargs["max_speakers"]), (0, 2, 5))
        self.assertIs(kwargs["should_stop"], stop)
        self.assertIs(kwargs["on_progress"], progress)

        # Biet chinh xac so nguoi thi bo khoang min/max.
        self.cfg.diarization_num_speakers = 3
        diarization.run_diarization(self.cfg, self.wav, self.json_out)
        kwargs = mod.calls[-1][2]
        self.assertEqual((kwargs["num_speakers"], kwargs["min_speakers"], kwargs["max_speakers"]), (3, 0, 0))

    def test_interrupted_becomes_stopped(self):
        def diarize(**kwargs):
            raise InterruptedError("STOPPED")
        self.use_module(fake_native(diarize))
        with self.assertRaises(Stopped):
            diarization.run_diarization(self.cfg, self.wav, self.json_out, should_stop=lambda: True)
        self.assertFalse(os.path.exists(self.json_out))

    def test_env_error_is_flagged(self):
        def diarize(**kwargs):
            raise RuntimeError("ENV_ERROR|Khong nap duoc onnxruntime.dll")
        self.use_module(fake_native(diarize))
        with self.assertRaises(diarization.DiarizationError) as ctx:
            diarization.run_diarization(self.cfg, self.wav, self.json_out)
        self.assertTrue(ctx.exception.env_error)
        self.assertIn("onnxruntime.dll", str(ctx.exception))
        self.assertNotIn("ENV_ERROR|", str(ctx.exception))

    def test_other_errors_are_not_env_errors(self):
        def diarize(**kwargs):
            raise RuntimeError("Khong giai ma duoc tep am thanh")
        self.use_module(fake_native(diarize))
        with self.assertRaises(diarization.DiarizationError) as ctx:
            diarization.run_diarization(self.cfg, self.wav, self.json_out)
        self.assertFalse(ctx.exception.env_error)
        self.assertIn("giai ma", str(ctx.exception))
        self.assertFalse(os.path.exists(self.json_out))


class TestNativeEnvironment(NativeTestCase):
    def test_ready_when_module_and_files_exist(self):
        self.use_module(fake_native())
        self.assertIsNone(diarization.missing_python_error(self.cfg))
        self.assertTrue(diarization.is_model_downloaded(self.cfg))

    def test_missing_model(self):
        self.use_module(fake_native())
        os.remove(self.emb)
        err = diarization.missing_python_error(self.cfg)
        self.assertIsNotNone(err)
        self.assertIn("campplus_zh_en_advanced.onnx", err)
        self.assertFalse(diarization.is_model_downloaded(self.cfg))
        with self.assertRaises(diarization.DiarizationError) as ctx:
            diarization.run_diarization(self.cfg, self.wav, self.json_out)
        self.assertTrue(ctx.exception.env_error)

    def test_missing_onnxruntime(self):
        self.use_module(fake_native())
        os.remove(os.path.join(self.runtime, "onnxruntime.dll"))
        self.assertIn("onnxruntime.dll", diarization.missing_python_error(self.cfg))

    def test_import_error(self):
        self.use_module(None)    # sys.modules[x] = None: import x nem ImportError
        err = diarization.missing_python_error(self.cfg)
        self.assertIsNotNone(err)
        self.assertIn("guzz_native", err)
        ok, info, lines = diarization.check_environment(self.cfg)
        self.assertEqual((ok, info), (False, {}))
        self.assertIn("guzz_native", lines[0])

    def test_check_environment_returns_info(self):
        mod = self.use_module(fake_native())
        self.cfg.diarization_device = "cuda"
        ok, info, lines = diarization.check_environment(self.cfg)
        self.assertTrue(ok)
        self.assertEqual(info["ort_version"], "1.22")
        self.assertEqual(lines, [])
        name, args, kwargs = mod.calls[-1]
        self.assertEqual((name, args, kwargs["device"]),
                         ("check_diarization_env", (self.runtime, self.seg, self.emb), "gpu"))

    def test_check_environment_env_error(self):
        def check(**kwargs):
            raise RuntimeError("ENV_ERROR|Khong co GPU")
        self.use_module(fake_native(check=check))
        seen = []
        ok, info, lines = diarization.check_environment(self.cfg, on_line=seen.append)
        self.assertEqual((ok, info, lines), (False, {}, ["Khong co GPU"]))
        self.assertEqual(seen, ["Khong co GPU"])


class TestPyannoteEngine(NativeTestCase):
    """engine = pyannote van chay worker trong runtime rieng nhu truoc."""

    def setUp(self):
        super().setUp()
        python = os.path.join(self.tmp.name, "python.exe")
        with open(python, "wb") as f:
            f.write(b"x")
        self.cfg = config.Config(diarization_enabled=True, diarization_engine=config.ENGINE_PYANNOTE,
                                 diarization_python=python, diarization_offline=True)

    def test_runs_the_worker(self):
        mod = self.use_module(fake_native())
        json_out = self.json_out

        def fake_run(cmd, env, timeout, should_stop=None, on_line=None, on_progress=None):
            with open(json_out, "w", encoding="utf-8") as f:
                json.dump(RESULT, f)
            return 0, "", []

        self.assertFalse(diarization.is_native(self.cfg))
        self.assertIsNone(diarization.missing_python_error(self.cfg))
        with mock.patch.object(diarization, "_run", side_effect=fake_run) as run:
            diarization.run_diarization(self.cfg, self.wav, json_out)
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:2], [self.cfg.diarization_python_path(), diarization.DIARIZATION_WORKER])
        self.assertIn("--model", cmd)
        self.assertEqual(mod.calls, [])

    def test_missing_python_still_reported(self):
        self.use_module(None)    # thieu guzz_native khong anh huong engine pyannote
        os.remove(self.cfg.diarization_python)
        err = diarization.missing_python_error(self.cfg)
        self.assertIn("python", err.lower())
        self.assertNotIn("guzz_native", err)


if __name__ == "__main__":
    unittest.main()
