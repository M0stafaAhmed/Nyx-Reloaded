"""Build Windows CUDA Studio or the Linux CPU smoke-test profile."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "studio/frontend"
CANDIDATE = ROOT / ".nyx"
VENV = CANDIDATE / "venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def cuda_python():
    variant = os.environ.get("NYX_CUDA_BUILD", "cu126")
    if variant not in ("cu126", "cu128"):
        raise ValueError("Unknown NYX CUDA build")
    return CANDIDATE / f"venv-{variant}/Scripts/python.exe"


def run(*args, cwd=ROOT, env=None):
    subprocess.run(args, cwd=cwd, check=True, env=env)


def prepare_cuda_python(uv, reuse_minor):
    """Select only the application interpreter. Leave the maintenance venv alone."""
    from standalone import legacy_cache

    gpu = cuda_python().parents[1]
    existing = legacy_cache.runtime_minor(gpu)
    if reuse_minor is not None and reuse_minor not in legacy_cache.SUPPORTED_MINORS:
        raise ValueError("Unsupported CUDA Python selection")
    if existing is not None:
        if reuse_minor is not None and existing != reuse_minor:
            raise ValueError("CUDA Python changed since selection. Preserving this installation.")
        # The regular CUDA setup checks ownership, readiness and the kernel.
        print(f"NYX | Keeping existing CUDA Python 3.{existing}.")
        return
    if reuse_minor in (None, 12):
        return  # setup_cuda creates the default environment from the bootstrap.

    managed = ROOT / ".nyx-tools/python"
    if managed.resolve() != managed or managed.is_symlink() or managed.is_junction():
        raise ValueError("Use a direct directory for NYX managed Python.")
    env = os.environ.copy()
    for key in ("UV_PYTHON", "UV_PYTHON_PREFERENCE", "UV_NO_MANAGED_PYTHON",
                "UV_VENV_CLEAR", "UV_VENV_SEED", "UV_SYSTEM_PYTHON", "VIRTUAL_ENV", "CONDA_PREFIX"):
        env.pop(key, None)
    env.update(UV_PYTHON_INSTALL_DIR=str(managed), UV_MANAGED_PYTHON="1", UV_NO_CONFIG="1")
    version = f"3.{reuse_minor}"
    print(f"NYX | Preparing private Python {version} for the local Torch build.", flush=True)
    run(uv, "python", "install", version, "--no-bin", "--no-registry", env=env)
    if os.path.lexists(gpu) or gpu.resolve() != gpu:
        raise ValueError("CUDA directory appeared during setup. Preserving it unchanged.")
    run(uv, "venv", gpu, "--python", version, "--offline", "--no-project", env=env)
    if legacy_cache.runtime_minor(gpu) != reuse_minor or not cuda_python().is_file():
        raise ValueError("Unexpected managed CUDA environment. No packages installed.")
    run(cuda_python(), "-I", "-B", "-c",
        "import sys,sysconfig; from pathlib import Path; "
        "ok = (sys.implementation.name == 'cpython' and sys.version_info[:2] == (3,int(sys.argv[1])) "
        "and sysconfig.get_platform() == 'win-amd64' and not sysconfig.get_config_var('Py_GIL_DISABLED') "
        "and Path(sys.base_prefix).resolve().is_relative_to(Path(sys.argv[2]).resolve())); "
        "sys.exit(0 if ok else 'Expected managed Windows x64 CPython')",
        str(reuse_minor), managed, env=env)
    (gpu / ".nyx-setup").touch(exist_ok=False)


def refresh_build(base):
    """Retire stale build outputs once after a source update. Preserve the environments."""
    pending = base / ".rebuild-required"
    if not pending.exists():
        return
    paths = [base / ".wheel-ready", base / "wheels", *base.glob("venv-*/.nyx-ready")]
    if not pending.is_dir() or any(p.resolve() != p for p in [pending, *paths]):
        raise ValueError("Unexpected build path. Existing files preserved.")
    print("NYX | Application files changed. Rebuilding with the existing tools and environments.")
    saved = Path(tempfile.mkdtemp(prefix="previous-build-", dir=base))
    for path in paths:
        if path.exists():
            target = saved / path.relative_to(base)
            target.parent.mkdir(exist_ok=True)
            path.rename(target)
    # Retain the flag until all moves finish so an interrupted refresh can resume.
    pending.rmdir()


def main(*, installer=False, seed=None, reuse_minor=None):
    if sys.version_info[:2] != (3, 12):
        raise SystemExit("Use the Python 3.12 installer. CUDA Python is selected separately.")
    marker = CANDIDATE / ".nyx-installer"
    resume = installer and marker.is_file() and not marker.is_symlink()
    if (CANDIDATE.exists() and not resume) or CANDIDATE.resolve() != CANDIDATE:
        raise SystemExit("Use a fresh clone. The existing .nyx directory will not be changed.")
    if not resume and ((APP / "node_modules").exists() or (APP / "dist").exists()):
        raise SystemExit("Use a fresh clone without frontend build output.")
    npm = shutil.which("npm")
    uv = shutil.which("uv")
    if not npm or not uv:
        raise SystemExit("Install Node/npm and uv first.")
    if not resume:
        CANDIDATE.mkdir()
        if installer:
            marker.touch(exist_ok=False)
    wheels = CANDIDATE / "wheels"
    done = CANDIDATE / ".wheel-ready"
    for path in (APP / "node_modules", APP / "dist", wheels, VENV, PYTHON, done):
        if path.resolve() != path and os.name == "nt":
            raise SystemExit(f"Refusing redirected build path: {path}")
    if resume:
        refresh_build(CANDIDATE)
    if not (resume and done.is_file()):
        print("NYX | Preparing interface dependencies. Missing npm packages may download.", flush=True)
        run(npm, "ci", "--prefer-offline", "--ignore-scripts", "--no-audit", "--no-fund", cwd=APP)
        run(npm, "run", "build", cwd=APP)
        print("NYX | Packaging NYX from this checkout.", flush=True)
        run(uv, "build", "--wheel", "--out-dir", wheels)
    wheel, = wheels.glob("*.whl")
    with zipfile.ZipFile(wheel) as archive:
        for name in ("native_r4/chat.py", "native_r4/nyx_catalog.json", "native_r4/methods.json",
                     "r2/studio.py", "studio/frontend/dist/index.html", "studio/LICENSE.AGPL-3.0",
                     "studio/backend/core/training/decision_trainer.py",
                     "unsloth/_vendor/clef/joint_schema_model.py"):
            archive.getinfo(name)
    if installer and not done.exists():
        done.touch(exist_ok=False)
    if not (resume and PYTHON.is_file()):
        run(uv, "venv", VENV, "--python", sys.executable)
    if os.name == "nt":
        # Keep the bootstrap interpreter lightweight for backup and repair commands.
        env = os.environ.copy()
        env.pop("NYX_LOCAL_PACKAGE_SOURCE", None)
        env.pop("NYX_REQUIRE_LOCAL_TORCH", None)
        if installer and seed:
            env["NYX_LOCAL_PACKAGE_SOURCE"] = str(seed)
            prepare_cuda_python(uv, reuse_minor)
            if reuse_minor is not None:
                env["NYX_REQUIRE_LOCAL_TORCH"] = "1"
        run(PYTHON, "-I", "-B", ROOT / "standalone/setup_cuda.py", env=env)
        print("NYX | Decision GPU check passed. Running installation tests.", flush=True)
        run(cuda_python(), "-B", "-m", "unittest",
            "discover", "-s", "standalone")
        print("Windows CUDA build ready.")
        return
    # Linux UI verification only.
    run(uv, "pip", "install", "--python", PYTHON, "--no-deps", "--index-url",
        "https://download.pytorch.org/whl/cpu", "torch==2.16.0+cpu")
    deps = ROOT / "studio/backend/requirements/single-env"
    run(uv, "pip", "install", "--python", PYTHON, f"{wheel}[studio,huggingfacenotorch]",
        "torch==2.16.0+cpu", "-c", deps / "constraints.txt")
    run(uv, "pip", "check", "--python", PYTHON)
    run(PYTHON, "-B", "-m", "unittest", "discover", "-s", "standalone")
    print("Isolated CPU build ready. Use --plain for the initial smoke test.")


if __name__ == "__main__":
    main()
