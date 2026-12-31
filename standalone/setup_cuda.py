"""Add a dedicated Windows CUDA runtime to an existing NYX standalone build."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / ".nyx"
GPU = BASE / "venv-cu126"
PYTHON = GPU / "Scripts/python.exe"
READY = GPU / ".nyx-ready"
OWNER = GPU / ".nyx-setup"
INDEX = "https://download.pytorch.org/whl/cu126"
TORCH = ("torch==2.11.0+cu126", "torchvision==0.26.0+cu126", "torchaudio==2.11.0+cu126")
# Match the Windows Clef stack independently of the CPU smoke-test interpreter.
EXTRA = ("triton-windows==3.6.0.post26", "peft==0.18.1", "sentence-transformers==5.2.3",
         "unsloth-zoo==2026.12.14", "xformers==0.0.35", "torchao==0.17.0",
         "cut-cross-entropy==25.1.1", "timm==1.0.28")

PROBE = """
import torch
if torch.__version__ != '2.11.0+cu126' or not torch.cuda.is_available():
    raise SystemExit('NYX | CUDA unavailable to PyTorch ' + torch.__version__)
# GPU enumeration alone does not prove that this wheel has kernels for the card.
if (torch.ones(4, device='cuda') + 1).sum().item() != 8:
    raise SystemExit('NYX | CUDA kernel check failed')
print('NYX | Decision CUDA verified |', torch.__version__, '|', torch.cuda.get_device_name(0))
"""


def direct(path):
    if path.is_symlink() or path.is_junction() or path.resolve() != path:
        raise SystemExit(f"Refusing redirected path: {path}")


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
        subprocess.run([uv, "venv", GPU, "--python", sys.executable], check=True, cwd=ROOT)
        OWNER.touch(exist_ok=False)
    print("NYX | Preparing isolated CUDA 12.6 environment for Decision models", flush=True)
    pip = [uv, "pip", "install", "--python", PYTHON]
    subprocess.run([*pip, "--no-deps", "--index-url", INDEX, *TORCH], check=True, cwd=ROOT)
    subprocess.run([*pip, f"{wheel}[studio,huggingfacenotorch]", *TORCH, *EXTRA,
                    "-c", ROOT / "studio/backend/requirements/single-env/constraints.txt"],
                   check=True, cwd=ROOT)
    subprocess.run([uv, "pip", "check", "--python", PYTHON], check=True, cwd=ROOT)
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
