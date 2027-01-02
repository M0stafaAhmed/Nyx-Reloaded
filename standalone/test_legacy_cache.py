"""Cache-first installation checks using only disposable package fixtures."""
import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from standalone import setup_cuda as cuda, legacy_cache


def fake_wheel(folder, name, version, tag="cp312-cp312-win_amd64"):
    info = folder / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "WHEEL").write_text(f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n", encoding="ascii")
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="ascii")
    (folder / name).mkdir()
    (folder / name / "__init__.py").write_bytes(b"# sample\n")
    rows = []
    for path in folder.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            sha = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            rows.append(f"{path.relative_to(folder).as_posix()},sha256={sha},{len(data)}\n")
    (info / "RECORD").write_text("".join(rows) + f"{info.name}/RECORD,,\n", encoding="utf8")
    return info


def installed_copy(site, spec, tag="cp312-cp312-win_amd64"):
    """Create an installed distribution complete with generated Windows launcher records."""
    name, version = spec.split("==")
    info = site / f"{name}-{version}.dist-info"
    info.mkdir(parents=True)
    module = site / name / "__init__.py"
    module.parent.mkdir()
    module.write_bytes(b"# isolated test package\n")
    (info / "WHEEL").write_text(f"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: {tag}\n")
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n")
    with (info / "RECORD").open("w", encoding="utf8", newline="") as record:
        for file in (module, info / "WHEEL", info / "METADATA"):
            data = file.read_bytes()
            checksum = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
            record.write(f"{file.relative_to(site).as_posix()},sha256={checksum},{len(data)}\n")
        record.write(f"{info.name}/RECORD,,\n{info.name}/INSTALLER,,\n../../Scripts/old.exe,,\n")
    return info


class LegacyCache(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = self.enterContext(patch("builtins.print"))
        self.enterContext(patch("sys.stderr"))
        base = Path(tmp.name).resolve()
        self.old = base / "original/cache/uv/archive-v0"
        self.user_cache = base / "windows/uv/cache/archive-v0"
        self.enterContext(patch.object(legacy_cache, "windows_uv_archive", return_value=self.user_cache))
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

    def test_installed_trio_offline_without_studio_or_old_launchers(self):
        source = self.base.parent / "Old NYX"
        site = source / f"source/previous/.nyx/venv-{cuda.VARIANT}/Lib/site-packages"
        for spec in cuda.TORCH:
            installed_copy(site, spec)
        before = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
        with patch.dict(os.environ, NYX_LOCAL_PACKAGE_SOURCE=str(source), NYX_CUDA_BUILD=cuda.VARIANT), \
             patch.object(subprocess, "run", side_effect=self.run_command):
            cuda.dependencies("uv", self.wheel)
        self.assertTrue(all("--offline" in a for a in self.calls if "install" in a))
        self.assertFalse(any("--index-url" in a for a in self.calls))
        self.assertEqual(before, {p: p.read_bytes() for p in source.rglob("*") if p.is_file()})

    def test_original_studio_supplies_only_missing_packages_with_copy(self):
        source = self.base.parent / "NYX-legacy"
        source.mkdir()
        site = self.old.parents[2] / "unsloth_studio/Lib/site-packages"
        pins = dict(spec.split("==") for spec in cuda.TORCH)
        for spec in cuda.TORCH:
            installed_copy(site, spec)
        # Reproduce one damaged archive and a valid audio wheel in another cache.
        self.local(cuda.TORCH[1])
        (self.old / "torchvision/torchvision/__init__.py").write_bytes(b"# broken\n")
        fake_wheel(self.user_cache / "valid", "torchaudio", pins["torchaudio"])
        def files():
            return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.base.parent.rglob("*") if p.is_file()}
        before = files()
        self.assertEqual(legacy_cache.collect(self.old, None, pins, None, cuda.VARIANT), {})
        self.assertEqual(legacy_cache.collect(self.old, None, pins, source, cuda.VARIANT), {
            "torch": "original Studio environment", "torchvision": "original Studio environment",
            "torchaudio": "Windows uv cache"})
        messages = "\n".join(str(args[0]) for args, _ in self.log.call_args_list)
        self.assertIn("Studio uv cache | rejected torchvision-", messages)
        self.assertIn("digest mismatch", messages)
        with patch.dict(os.environ, NYX_LOCAL_PACKAGE_SOURCE=str(source)), \
             patch.object(subprocess, "run", side_effect=self.run_command):
            cuda.dependencies("uv", self.wheel)
        self.assertFalse(any("--index-url" in a for a in self.calls))
        self.assertTrue(all("--offline" in a for a in self.calls if "install" in a))
        self.assertEqual(before, files())

    def test_decision_fallback_and_unusable_original_studio(self):
        source = self.base.parent / "NYX-legacy"
        site = self.old.parents[2] / "unsloth_studio/Lib/site-packages"
        pins = dict(spec.split("==") for spec in cuda.TORCH)
        installed_copy(site, cuda.TORCH[0], "cp311-cp311-win_amd64")
        installed_copy(site, cuda.TORCH[1])
        (site / "torchvision/__init__.py").unlink()
        installed_copy(site, "torchaudio==2.11.0+cpu")
        installed_copy(source / "decision/.venv/Lib/site-packages", cuda.TORCH[0])
        hits = legacy_cache.collect(self.old, None, pins, source, cuda.VARIANT)
        self.assertEqual(hits, {"torch": "NYX Decision environment"})
        messages = "\n".join(str(args[0]) for args, _ in self.log.call_args_list)
        self.assertIn("missing file (__init__.py)", messages)
        self.assertIn("torchaudio==2.11.0+cpu", messages)
        self.assertNotIn(str(site), messages)

    @unittest.skipUnless(shutil.which("uv"), "uv not installed")
    def test_real_uv_reinstalls_from_legacy_site_without_using_its_interpreter(self):
        source = self.base.parent / "NYX-legacy"
        source.mkdir()
        site = self.old.parents[2] / "unsloth_studio/Lib/site-packages"
        pins = dict(spec.split("==") for spec in cuda.TORCH[:1])
        info = fake_wheel(self.base / "input", "torch", pins["torch"], "py3-none-any")
        legacy_cache.pack(info, self.base, pins)
        def offline_install(folder, target):
            wheel, = folder.glob("*.whl")
            subprocess.run(["uv", "pip", "install", "--no-config", "--offline", "--no-index",
                            "--no-cache", "--no-deps", "--python", sys.executable,
                            "--target", str(target), str(wheel)], capture_output=True, check=True)
        offline_install(self.base, site)
        target = self.base / "staged"
        target.mkdir()
        hits = legacy_cache.collect(self.old, target, pins, source, cuda.VARIANT)
        self.assertEqual(hits, {"torch": "original Studio environment"})
        offline_install(target, self.base / "independent")
        self.assertEqual((self.base / "independent/torch/__init__.py").read_bytes(), b"# sample\n")

    def test_preview_and_build_agree_across_caches_after_corruption(self):
        source = self.base.parent / "NYX-legacy"
        checkout = source / "source/old/.nyx"
        pins = dict(s.split("==") for s in cuda.TORCH)
        site = checkout / f"venv-{cuda.VARIANT}/Lib/site-packages"
        installed_copy(site, cuda.TORCH[0])
        (site / "torch/__init__.py").write_bytes(b"damaged")
        fake_wheel(source / "data/studio/cache/uv/archive-v0/a", "torch", pins["torch"])
        fake_wheel(checkout / "home/.unsloth/studio/cache/uv/archive-v0/b", "torchvision", pins["torchvision"])
        self.local(cuda.TORCH[2])
        (self.old / "torchaudio/torchaudio/__init__.py").write_bytes(b"bad")
        fake_wheel(self.user_cache / "c", "torchaudio", pins["torchaudio"])
        before = self.snapshot()
        preview = legacy_cache.collect(self.old, None, pins, source, cuda.VARIANT)
        self.assertEqual(preview, {"torch": "data/studio uv cache", "torchvision": "NYX home uv cache",
                                   "torchaudio": "Windows uv cache"})
        self.assertFalse(list(self.base.iterdir()))
        with patch.dict(os.environ, NYX_LOCAL_PACKAGE_SOURCE=str(source), NYX_CUDA_BUILD=cuda.VARIANT):
            self.assertEqual(legacy_cache.stage(self.old, self.base, pins), set(preview))
        self.assertEqual(len(list(self.base.glob("*.whl"))), 3)
        self.assertEqual(before, self.snapshot())

    def test_preview_never_counts_wrong_build_incomplete_or_corrupt_cache(self):
        source = self.base.parent / "NYX-legacy"
        source.mkdir()
        pins = dict(s.split("==") for s in cuda.TORCH)
        fake_wheel(self.old / "one", "torch", "2.11.0+cpu")
        self.local(cuda.TORCH[1])
        (self.old / "torchvision/torchvision/__init__.py").write_bytes(b"# broken\n")
        info = self.local(cuda.TORCH[2])
        (info / "RECORD").unlink()
        before = self.snapshot()
        self.assertEqual(legacy_cache.collect(self.old, None, pins, source, cuda.VARIANT), {})
        self.assertEqual(before, self.snapshot())
        self.assertFalse(list(self.base.iterdir()))

    def test_legacy_single_environment_requires_exact_cuda_variant(self):
        source = self.base.parent / "renamed"
        site = source / "source/standalone/.nyx/venv/Lib/site-packages"
        info = installed_copy(site, "torch==2.11.0+cu126")
        self.assertEqual(list(legacy_cache.installed_torch(source, "cu126")), [info])
        self.assertEqual(list(legacy_cache.installed_torch(source, "cu128")), [])

    def test_wrong_build_bad_tag_or_corrupt_install_cannot_seed(self):
        source = self.base.parent / "NYX-legacy"
        site = source / f"source/old/.nyx/venv-{cuda.VARIANT}/Lib/site-packages"
        installed_copy(site, cuda.TORCH[0])
        (site / "torch/__init__.py").write_bytes(b"changed")
        installed_copy(site, cuda.TORCH[1], "cp311-cp311-win_amd64")
        info = installed_copy(site, cuda.TORCH[2])
        with (info / "RECORD").open("a") as record:
            record.write("torchaudio/../../outside,sha256=bogus,4\n")
        with patch.dict(os.environ, NYX_LOCAL_PACKAGE_SOURCE=str(source), NYX_CUDA_BUILD=cuda.VARIANT):
            hits = legacy_cache.stage(self.old, self.base, dict(s.split("==") for s in cuda.TORCH))
        self.assertEqual(hits, set())
        self.assertFalse(list(self.base.glob("*.whl")))
        other = "cu128" if cuda.VARIANT == "cu126" else "cu126"
        self.assertEqual(list(legacy_cache.installed_torch(source, other)), [])

    @unittest.skipUnless(shutil.which("uv"), "uv not installed")
    def test_rebuilt_package_installs_with_real_uv_offline(self):
        info = installed_copy(self.base / "site", cuda.TORCH[0], "py3-none-any")
        legacy_cache.pack(info, self.base, dict(s.split("==") for s in cuda.TORCH), installed=True)
        wheel, = self.base.glob("*.whl")
        with zipfile.ZipFile(wheel) as archive:
            self.assertFalse(any("old.exe" in entry or "INSTALLER" in entry for entry in archive.namelist()))
            self.assertNotIn(b"old.exe", archive.read(info.name + "/RECORD"))
        target = self.base / "isolated"
        subprocess.run(["uv", "pip", "install", "--offline", "--no-cache", "--no-index",
                        "--no-config", "--no-deps", "--python", sys.executable, "--target", str(target),
                        str(wheel)], capture_output=True, check=True)
        self.assertEqual((target / "torch/__init__.py").read_bytes(), b"# isolated test package\n")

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
        (self.gpu / "pyvenv.cfg").write_text("version_info = 3.12.16\n")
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
        (self.old / "torch/torch/__init__.py").write_bytes(b"# broken\n")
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
