"""Add a dedicated Windows CUDA runtime to an existing NYX standalone build."""
import os
from importlib import metadata
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    # Start-NYX invokes this file with -I, which omits the script directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import legacy_cache
else:
    from . import legacy_cache

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".nyx"
LEGACY = Path.home() / ".unsloth/studio/cache/uv/archive-v0"
OBSERVED = Path(__file__).with_name("windows-cu126-observed.txt")


def torch_build(variant):
    if variant not in ("cu126", "cu128"):
        raise ValueError("Unknown NYX CUDA build")
    return tuple(f"{name}=={version}+{variant}" for name, version in (
        ("torch", "2.11.0"), ("torchvision", "0.26.0"), ("torchaudio", "2.11.0")))


VARIANT = os.environ.get("NYX_CUDA_BUILD", "cu126")
TORCH = torch_build(VARIANT)
GPU = BASE / ("venv-" + VARIANT)
PYTHON = GPU / "Scripts/python.exe"
READY = GPU / ".nyx-ready"
OWNER = GPU / ".nyx-setup"
INDEX = "https://download.pytorch.org/whl/" + VARIANT
# Match the Windows Clef stack independently of the CPU smoke-test interpreter.
EXTRA = ("triton-windows==3.6.0.post26", "peft==0.18.1", "sentence-transformers==5.2.3",
         "unsloth-zoo==2026.12.14", "xformers==0.0.35", "torchao==0.17.0",
         "cut-cross-entropy==25.1.1", "timm==1.0.28")

PROBE = f"""
import torch
if torch.__version__ != '2.11.0+{VARIANT}' or not torch.cuda.is_available():
    raise SystemExit('NYX | CUDA unavailable to PyTorch ' + torch.__version__)
# GPU enumeration alone does not prove that this wheel has kernels for the card.
if (torch.ones(4, device='cuda') + 1).sum().item() != 8:
    raise SystemExit('NYX | CUDA kernel check failed')
print('NYX | Decision CUDA verified |', torch.__version__, '|', torch.cuda.get_device_name(0))
"""


def direct(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise SystemExit(f"Refusing redirected path: {path}")


def run_uv(args, **kwargs):
    # Never hand uv the original cache, even when launched from Studio's shell.
    env = os.environ.copy()
    for key in ("UV_CACHE_DIR", "UV_LINK_MODE", "UV_REINSTALL", "UV_REINSTALL_PACKAGE",
                "UV_REFRESH", "UV_REFRESH_PACKAGE", "UV_UPGRADE", "UV_UPGRADE_PACKAGE"):
        env.pop(key, None)
    return subprocess.run([*args, "--no-config"], env=env, cwd=ROOT, **kwargs)


def remaining(args):
    # A download is useful only for missing artifacts. Never retry a failed
    # installation (permissions, bad wheel, disk full) as a network operation.
    result = run_uv([*args, "--offline"], capture_output=True)
    if result.returncode == 0:
        return
    message = result.stderr.lower()
    if not any(x in message for x in (b"no solution found", b"not found in the cache",
                                      b"network connectivity is disabled", b"network is disabled",
                                      b"not available in the cache")):
        sys.stderr.write(result.stderr.decode(errors="replace"))
        raise subprocess.CalledProcessError(result.returncode, args)
    print("NYX | Resolving missing packages with uv", flush=True)
    run_uv(args, check=True)


def dependencies(uv, wheel):
    versions = [s for s in OBSERVED.read_text("utf8").splitlines() if s and not s.startswith("#")]
    pins = dict(s.split("==") for s in (*versions, *EXTRA, *TORCH))
    # On restart skip work already completed in the dedicated CUDA venv.
    installed = set()
    for dist in metadata.distributions(path=[str(GPU / "Lib/site-packages")]):
        name = re.sub(r"[-_.]+", "-", dist.metadata.get("Name", "")).lower()
        if name in pins and dist.version == pins[name]:
            installed.add(name)
            del pins[name]
    pip = [uv, "pip", "install", "--python", PYTHON, "--link-mode", "copy"]
    print("NYX | Checking original Studio cache (read only)", flush=True)
    with tempfile.TemporaryDirectory(dir=BASE, prefix="cached-") as work:
        hits = legacy_cache.stage(LEGACY, Path(work), pins)
        local = [f"{key}=={pins[key]}" for key in sorted(hits)]
        if local:
            run_uv([*pip, "--offline", "--no-index", "--no-deps", "--no-cache",
                    "--find-links", work, *local], check=True)
        print(f"NYX | Studio cache | {len(local)} compatible packages", flush=True)
    missing = []
    for spec in TORCH:
        name = spec.split("==")[0]
        if name in installed:
            print("NYX | Already installed |", spec, flush=True)
        elif name in hits:
            print("NYX | Studio cache hit |", spec, flush=True)
        else:
            missing.append(spec)
    if missing:
        print("NYX | Check uv cache then fetch missing CUDA packages |", *missing, flush=True)
        remaining([*pip, "--no-deps", "--index-url", INDEX, *missing])

    # Installed pins satisfy the resolver. Ask for network access only if the
    # standalone wheel's remaining dependencies cannot resolve offline.
    request = [*pip, f"{wheel}[studio,huggingfacenotorch]", *TORCH, *EXTRA,
               "-c", ROOT / "studio/backend/requirements/single-env/constraints.txt"]
    remaining(request)
    run_uv([uv, "pip", "check", "--python", PYTHON], check=True)


def install(uv, wheel):
    for path in (BASE, BASE / "wheels", wheel, GPU, GPU / "Scripts", PYTHON, OWNER, READY):
        direct(path)
    if not wheel.is_file() or wheel.parent != BASE / "wheels":
        raise SystemExit("Expected the candidate's built wheel")
    if READY.exists():
        if not (READY.is_file() and OWNER.is_file() and PYTHON.is_file()):
            raise SystemExit("Invalid CUDA environment. Preserving it unchanged.")
        probe()
        return
    if not uv:
        raise SystemExit("Install uv to prepare the CUDA environment")
    if GPU.exists():
        if not OWNER.is_file() or not PYTHON.is_file():
            raise SystemExit("Unrecognized CUDA environment. Preserving it unchanged.")
    else:
        run_uv([uv, "venv", GPU, "--python", sys.executable, "--offline"], check=True)
        OWNER.touch(exist_ok=False)
    print(f"NYX | Preparing isolated {VARIANT} environment for Decision models", flush=True)
    dependencies(uv, wheel)
    probe()
    READY.touch(exist_ok=False)


def probe():
    subprocess.run([PYTHON, "-I", "-B", "-c", PROBE], check=True, cwd=ROOT)


if __name__ == "__main__":
    if (os.name != "nt" or sys.version_info[:2] != (3, 12)
            or Path(sys.prefix).resolve() != BASE / "venv"):
        raise SystemExit("Use Start-NYX.ps1 in the Windows candidate")
    wheels = list((BASE / "wheels").glob("unsloth-*.whl"))
    uv = shutil.which("uv")
    if len(wheels) != 1:
        raise SystemExit("Expected exactly one standalone wheel in .nyx/wheels")
    install(uv, wheels[0])
