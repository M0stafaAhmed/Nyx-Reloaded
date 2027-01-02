"""File-level tests for the Windows CUDA interpreter selection and provisioning."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from standalone import build, legacy_cache as cache, local_setup, setup_cuda
from standalone.test_legacy_cache import fake_wheel, installed_copy


class RuntimeSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = Path(tmp.name).resolve()
        self.old = self.disk / "NYX legacy"
        self.old.mkdir()
        self.archive = self.disk / "Studio/cache/uv/archive-v0"
        self.site = self.disk / "Studio/unsloth_studio/Lib/site-packages"
        self.new = self.disk / "New NYX"
        self.base = self.new / ".nyx"
        self.base.mkdir(parents=True)
        self.variant = setup_cuda.VARIANT
        self.gpu = self.base / ("venv-" + self.variant)
        self.pins = dict(p.split("==") for p in setup_cuda.torch_build(self.variant))
        self.enterContext(patch.object(cache, "windows_uv_archive", return_value=None))
        self.enterContext(patch.object(setup_cuda, "LEGACY", self.archive))
        self.enterContext(patch.object(build, "ROOT", self.new))
        self.enterContext(patch.object(build, "CANDIDATE", self.base))
        self.enterContext(patch.object(local_setup.install, "ROOT", self.new))
        self.enterContext(patch.dict(os.environ, NYX_CUDA_BUILD=self.variant))
        self.log = self.enterContext(patch("builtins.print"))

    def select(self, existing=None):
        return cache.select_runtime(self.archive, self.pins, self.old, self.variant, existing)

    def test_match_windows_cpython_tags(self):
        for minor in (12, 13):
            other = 25 - minor
            self.assertTrue(cache.compatible_tag(f"cp3{minor}-cp3{minor}-win_amd64", minor))
            self.assertTrue(cache.compatible_tag("py3-none-any", minor))
            self.assertTrue(cache.compatible_tag("cp39-abi3-win_amd64", minor))
            for tag in (f"cp3{other}-cp3{other}-win_amd64", "cp313-cp313t-win_amd64",
                        "cp311-cp311-win_amd64", "cp313-cp313-win_arm64",
                        "cp313-cp313-manylinux_2_28_x86_64", "cp314-abi3-win_amd64"):
                self.assertFalse(cache.compatible_tag(tag, minor), tag)
        self.assertFalse(cache.compatible_tag("cp313-abi3-win_amd64", 12))
        self.assertTrue(cache.compatible_tag("cp313-abi3-win_amd64", 13))

    def test_studio_313_beats_312_audio_and_reuses_all_three(self):
        fake_wheel(self.archive / "audio312", "torchaudio", self.pins["torchaudio"])
        for key, version in self.pins.items():
            installed_copy(self.site, f"{key}=={version}", "cp313-cp313-win_amd64")
        minor, hits = self.select()
        self.assertEqual((minor, set(hits)), (13, set(self.pins)))
        self.assertEqual(set(hits.values()), {"original Studio environment"})
        with patch.object(local_setup, "offline_status", side_effect=AssertionError("unexpected uv")):
            self.assertEqual(local_setup.package_plan(self.old, self.variant, preview=True), 13)
        self.assertFalse(self.gpu.exists())
        self.gpu.mkdir()
        (self.gpu / "pyvenv.cfg").write_text("version_info = 3.13.18\n")
        with patch.dict(os.environ, NYX_LOCAL_PACKAGE_SOURCE=str(self.old), NYX_REQUIRE_LOCAL_TORCH="1"), \
                tempfile.TemporaryDirectory(dir=self.base) as out:
            self.assertEqual(cache.stage(self.archive, Path(out), self.pins), set(self.pins))
            names = list(Path(out).glob("*.whl"))
            self.assertEqual(len(names), 3)
            self.assertTrue(all("cp313-cp313-win_amd64" in p.name for p in names))
            (self.site / "torch/__init__.py").write_bytes(b"changed while copying")
            with tempfile.TemporaryDirectory(dir=self.base) as second, self.assertRaisesRegex(SystemExit, "before downloading"):
                cache.stage(self.archive, Path(second), self.pins)

    def test_no_mixing_or_unverified_switch(self):
        installed_copy(self.site, "torch==" + self.pins["torch"], "cp313-cp313-win_amd64")
        fake_wheel(self.archive / "audio", "torchaudio", self.pins["torchaudio"])
        minor, hits = self.select()
        self.assertEqual((minor, set(hits)), (13, {"torch"}))
        with patch.object(local_setup, "offline_status", return_value="offline") as probe:
            self.assertEqual(local_setup.package_plan(self.old, self.variant, preview=True), 13)
            self.assertEqual(len(probe.call_args_list), 2)
            self.assertTrue(all(call.args[2] == 13 for call in probe.call_args_list))
        self.assertEqual(self.select(12), (12, {"torchaudio": "Studio uv cache"}))
        (self.site / "torch/__init__.py").write_bytes(b"bad")
        self.assertEqual(self.select(), (12, {"torchaudio": "Studio uv cache"}))
        fake_wheel(self.archive / "wrong", "torch", "2.14.0+" + self.variant, "cp313-cp313-win_amd64")
        self.assertEqual(self.select()[0], 12)

    def test_312_preferred_when_both_have_torch(self):
        for minor in (12, 13):
            fake_wheel(self.archive / str(minor), "torch", self.pins["torch"], f"cp3{minor}-cp3{minor}-win_amd64")
        self.assertEqual(self.select()[0], 12)
        self.assertEqual(self.select(13)[0], 13)

    def test_uv_managed_minor_link_and_exact_interpreter(self):
        self.gpu.mkdir()
        config = self.gpu / "pyvenv.cfg"
        for version, expected in (("3.13", 13), ("3.12", 12), ("3.13.18", 13), ("3.12.16", 12)):
            with self.subTest(version=version):
                config.write_text(f"uv = 0.13.15\nversion_info = {version}\ninclude-system-site-packages = false\n")
                self.assertEqual(cache.runtime_minor(self.gpu), expected)
        for version in ("3.13t", "3.13.", "3.11", "3.14.0", "3.13\nversion = 3.12.16"):
            with self.subTest(version=version), self.assertRaises(ValueError):
                config.write_text(f"version_info = {version}\n")
                cache.runtime_minor(self.gpu)

    def test_installed_interpreter_is_never_replaced(self):
        self.gpu.mkdir()
        config = self.gpu / "pyvenv.cfg"
        config.write_text("version = 3.12.16\n")
        with patch.object(build, "run", side_effect=AssertionError("launch")):
            build.prepare_cuda_python("uv", 12)
            with self.assertRaises(ValueError):
                build.prepare_cuda_python("uv", 13)
            self.assertEqual(config.read_text(), "version = 3.12.16\n")
            config.write_text("version = 3.11.14\n")
            with self.assertRaises(ValueError):
                build.prepare_cuda_python("uv", None)

    def test_private_interpreter_has_ownership_only_after_checks(self):
        def launch(*args, **kwargs):
            if args[1] == "venv":
                py = build.cuda_python()
                py.parent.mkdir(parents=True)
                py.touch()
                (self.gpu / "pyvenv.cfg").write_text("version_info = 3.13.18\n")
            if args[0] == build.cuda_python():
                raise subprocess.CalledProcessError(1, "unexpected interpreter")
        with patch.object(build, "run", side_effect=launch) as run:
            with self.assertRaises(subprocess.CalledProcessError):
                build.prepare_cuda_python("uv", 13)
            self.assertIn("--no-registry", run.call_args_list[0].args)
            self.assertEqual(run.call_args_list[0].kwargs["env"]["UV_PYTHON_INSTALL_DIR"],
                             str(self.new / ".nyx-tools/python"))
            self.assertIn("--offline", run.call_args_list[1].args)
            self.assertFalse((self.gpu / ".nyx-setup").exists())
            self.assertFalse((self.gpu / ".nyx-ready").exists())


if __name__ == "__main__":
    unittest.main()
