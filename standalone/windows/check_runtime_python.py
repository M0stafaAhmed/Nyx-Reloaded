"""Windows CI integration. Provision the real interpreter and install a tiny local wheel."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

from standalone import build, legacy_cache as cache, setup_cuda
from standalone.test_legacy_cache import installed_copy


def main():
    if sys.platform != "win32" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Run on the Windows CI host with the 3.12 bootstrap.")
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("The pinned uv binary is required.")
    with tempfile.TemporaryDirectory() as tmp:
        disk = Path(tmp).resolve()
        old, new = disk / "Old NYX", disk / "New NYX"
        old.mkdir()
        base = new / ".nyx"
        base.mkdir(parents=True)
        site = disk / "Studio/unsloth_studio/Lib/site-packages"
        archive = disk / "Studio/cache/uv/archive-v0"
        for spec in setup_cuda.TORCH:
            installed_copy(site, spec, "cp313-cp313-win_amd64")
        pins = dict(spec.split("==") for spec in setup_cuda.TORCH)
        with patch.object(cache, "windows_uv_archive", return_value=None), \
                patch.object(build, "ROOT", new), patch.object(build, "CANDIDATE", base), \
                patch.dict(os.environ, NYX_CUDA_BUILD=setup_cuda.VARIANT, NYX_LOCAL_PACKAGE_SOURCE=str(old),
                           NYX_REQUIRE_LOCAL_TORCH="1"):
            minor, hits = cache.select_runtime(archive, pins, old, setup_cuda.VARIANT)
            assert minor == 13 and set(hits) == set(pins)
            build.prepare_cuda_python(uv, minor)
            target = build.cuda_python()
            gpu = target.parents[1]
            for line in (gpu / "pyvenv.cfg").read_text(encoding="utf-8").splitlines():
                if line.startswith("version_info = "):
                    print("Managed CUDA Python", line)
            assert cache.runtime_minor(gpu) == 13 and (gpu / ".nyx-setup").is_file()
            assert not (gpu / ".nyx-ready").exists()
            with tempfile.TemporaryDirectory(dir=base) as stage:
                assert cache.stage(archive, Path(stage), pins) == set(pins)
                subprocess.run([uv, "pip", "install", "--python", target, "--no-config", "--offline",
                                "--no-index", "--no-deps", "--no-cache", "--find-links", stage,
                                *setup_cuda.TORCH], check=True)
            subprocess.run([target, "-I", "-B", "-c",
                            "import sys,torch,torchvision,torchaudio; assert sys.version_info[:2]==(3,13)"], check=True)
            build.prepare_cuda_python(uv, minor)
            print("PASS private Python 3.13, three local test wheels, offline install and resume. No GPU test.")


if __name__ == "__main__":
    main()
