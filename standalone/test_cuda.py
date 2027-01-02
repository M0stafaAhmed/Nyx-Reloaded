"""Offline checks. Only the workstation startup probe certifies kernel execution."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from standalone import setup_cuda as cuda


class CudaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("builtins.print"))
        base = Path(tmp.name).resolve()
        (base / "wheels").mkdir()
        self.wheel = base / "wheels/unsloth-test.whl"
        self.wheel.touch()
        gpu = base / "venv-cu126"
        self.enterContext(patch.multiple(cuda, BASE=base, GPU=gpu, LEGACY=base/"old", PYTHON=gpu/"Scripts/python.exe",
                                         OWNER=gpu/".nyx-setup", READY=gpu/".nyx-ready"))

    def test_setup_retry_and_recheck(self):
        def run(args, **kwargs):
            if kwargs.get("capture_output"):
                return subprocess.CompletedProcess(args, 0, b"", b"")
            self.assertTrue(kwargs["check"])
            if args[1] == "venv":
                cuda.PYTHON.parent.mkdir(parents=True)
                cuda.PYTHON.touch()
                (cuda.GPU / "pyvenv.cfg").write_text("version_info = 3.12.16\n")
        with patch.object(subprocess, "run", side_effect=run) as calls, patch.object(cuda, "probe") as probe:
            probe.side_effect = subprocess.CalledProcessError(1, "CUDA")
            with self.assertRaises(subprocess.CalledProcessError):
                cuda.install("uv", self.wheel)
            self.assertFalse(cuda.READY.exists())
            self.assertIn(cuda.TORCH[0], calls.call_args_list[1].args[0])
            self.assertEqual(calls.call_args.args[0][1:3], ["pip", "check"])
            probe.side_effect = None
            calls.reset_mock()
            cuda.install("uv", self.wheel)
            self.assertTrue(cuda.READY.is_file())
            self.assertEqual(calls.call_count, 3)
            calls.reset_mock()
            cuda.install("uv", self.wheel)
            calls.assert_not_called()
            self.assertEqual(probe.call_count, 3)

    def test_cuda_builds_and_probe_agree(self):
        from standalone import build
        for version in ("cu126", "cu128"):
            self.assertEqual(cuda.torch_build(version), (
                "torch==2.11.0+" + version, "torchvision==0.26.0+" + version, "torchaudio==2.11.0+" + version))
            with patch.dict("os.environ", NYX_CUDA_BUILD=version):
                self.assertIn("venv-" + version, build.cuda_python().parts)
        self.assertTrue(cuda.INDEX.endswith("/" + cuda.VARIANT))
        self.assertIn("2.11.0+" + cuda.VARIANT, cuda.PROBE)
        with self.assertRaises(ValueError):
            cuda.torch_build("cpu")

    def test_foreign_environment(self):
        cuda.GPU.mkdir()
        with patch.object(subprocess, "run") as run, self.assertRaises(SystemExit):
            cuda.install("uv", self.wheel)
        run.assert_not_called()

    def test_no_cpu_fallback(self):
        for version, available in [("2.16.0+cpu", False), ("2.11.0+cu126", False)]:
            torch = SimpleNamespace(__version__=version, cuda=SimpleNamespace(is_available=lambda: available))
            with patch.dict(sys.modules, torch=torch), self.assertRaisesRegex(SystemExit, "CUDA unavailable"):
                exec(cuda.PROBE, {})
