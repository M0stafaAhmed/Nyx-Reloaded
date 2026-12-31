"""Cache-first installation checks using only disposable package fixtures."""
import base64
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from standalone import setup_cuda as cuda, legacy_cache


def fake_wheel(folder, name, version, tag="cp312-cp312-win_amd64"):
    info = folder / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "WHEEL").write_text(f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n", encoding="ascii")
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="ascii")
    (folder / f"{name}.py").write_bytes(b"# sample\n")
    rows = []
    for path in folder.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            rows.append(f"{path.relative_to(folder).as_posix()},sha256={sha},{len(data)}\n")
    (info / "RECORD").write_text("".join(rows) + f"{info.name}/RECORD,,\n", encoding="utf8")
    return info


class LegacyCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch("sys.stderr"))
        base = Path(tmp.name).resolve()
        self.old = base / "original/cache/uv/archive-v0"
        self.base = base / "candidate"
        self.base.mkdir()
        self.gpu = self.base / "venv-cu126"
        self.wheel = self.base / "app.whl"
        self.enterContext(patch.multiple(cuda, BASE=self.base, GPU=self.gpu, LEGACY=self.old,
                                         PYTHON=self.gpu/"Scripts/python.exe"))
        self.enterContext(patch.dict(os.environ, UV_CACHE_DIR=str(self.old.parent)))
        self.calls = []

    def snapshot(self):
        return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                for p in self.old.parent.rglob("*")}

    def run_command(self, args, **kwargs):
        self.calls.append(args)
        self.assertNotIn("UV_CACHE_DIR", kwargs["env"])
        self.assertNotIn(str(self.old.parent), map(str, args))
        if "--find-links" in args:
            self.assertTrue({"--no-index", "--offline", "--no-deps"}.issubset(args))
            folder = Path(args[args.index("--find-links")+1])
            self.assertTrue(folder.is_relative_to(self.base))
            self.assertTrue(list(folder.glob("*.whl")))
        if "--index-url" in args and "--offline" in args:
            return subprocess.CompletedProcess(args, 1, b"", b"No solution found when resolving dependencies")
        return subprocess.CompletedProcess(args, 0, b"", b"")

    def local(self, spec):
        key, version = spec.split("==")
        return fake_wheel(self.old / key, key, version)

    def test_all_hits_do_not_need_network(self):
        for spec in cuda.TORCH:
            self.local(spec)
        before = self.snapshot()
        with patch.object(subprocess, "run", side_effect=self.run_command):
            cuda.dependencies("uv", self.wheel)
        self.assertEqual(before, self.snapshot())
        self.assertTrue(all("--offline" in a for a in self.calls if "install" in a))
        self.assertFalse(list(self.base.glob("cached-*")))

    def test_only_missing_audio_can_reach_cuda_index(self):
        for spec in cuda.TORCH[:2]:
            self.local(spec)
        before = self.snapshot()
        with patch.object(subprocess, "run", side_effect=self.run_command):
            cuda.dependencies("uv", self.wheel)
        self.assertEqual(before, self.snapshot())
        online = [a for a in self.calls if "install" in a and "--offline" not in a]
        self.assertEqual(len(online), 1)
        self.assertIn(cuda.INDEX, online[0])
        self.assertEqual(set(online[0]).intersection(cuda.TORCH), {cuda.TORCH[2]})

    def test_resume_does_not_repeat_torch(self):
        info = self.gpu / f"Lib/site-packages/torch-2.11.0+{cuda.VARIANT}.dist-info"
        info.mkdir(parents=True)
        (info / "METADATA").write_text(f"Name: torch\nVersion: 2.11.0+{cuda.VARIANT}\n")
        self.local(cuda.TORCH[0])
        with patch.object(subprocess, "run", side_effect=self.run_command):
            cuda.dependencies("uv", self.wheel)
        for args in self.calls:
            if "--no-deps" in args:
                self.assertNotIn(cuda.TORCH[0], args)
        self.assertFalse(any("--find-links" in a for a in self.calls))

    def test_invalid_records_and_incompatible_wheels_are_not_used(self):
        self.local(cuda.TORCH[0])
        (self.old / "torch/torch.py").write_bytes(b"# broken\n")
        info = self.local(cuda.TORCH[1])
        with (info / "RECORD").open("a") as f:
            f.write("../outside,sha256=abc,42\n")
        fake_wheel(self.old / "audio", "torchaudio", "2.11.0+cu126", "cp311-cp311-win_amd64")
        fake_wheel(self.old / "cpu", "torch", "2.11.0+cpu")
        self.assertFalse(legacy_cache.stage(self.old, self.base, dict(s.split("==") for s in cuda.TORCH)))
        self.assertFalse(list(self.base.glob("*.whl")))

    def test_cached_install_error_is_fatal(self):
        self.local(cuda.TORCH[0])
        with patch.object(subprocess, "run", side_effect=subprocess.CalledProcessError(1, "uv")) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                cuda.dependencies("uv", self.wheel)
        run.assert_called_once()
        self.assertIn("--offline", run.call_args.args[0])
        self.assertFalse(list(self.base.glob("cached-*")))

    def test_install_failure_never_turns_into_a_download(self):
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 1, b"", b"disk full")) as runner:
            with self.assertRaises(subprocess.CalledProcessError):
                cuda.remaining(["uv", "pip", "install"])
            runner.assert_called_once()
