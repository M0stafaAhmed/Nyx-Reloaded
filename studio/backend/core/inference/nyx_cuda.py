"""Optional GPU placement for GGUF files in the configured local models folder."""
from dataclasses import replace
import os
from pathlib import Path

from core.inference.llama_server_args import strip_shadowing_flags


def managed(intent):
    root = os.environ.get("NYX_MODEL_DIRECTORY")
    if not (root and intent.gguf_path and os.environ.get("NYX_GGUF_MAX_VRAM") == "1"):
        return False
    path = Path(intent.gguf_path)
    folder = Path(root)
    return (path.suffix.casefold() == ".gguf" and path.is_absolute() and path.parent == folder
            and path.resolve() == path and path.is_file() and not path.is_symlink())


def auto_intent(intent):
    # Never edit the saved model profile. Retain explicit context, cache and sampling options.
    args = strip_shadowing_flags(
        intent.extra_args or (), strip_context=False, strip_cache=False,
        strip_spec=False, strip_template=False, strip_split_mode=True,
        strip_tensor_split=True, strip_offload=True, strip_device=True,
        strip_mlock=True,
    )
    # These extra flags also bypass Auto but are deliberately preserved by the generic UI parser.
    cleaned = []
    tokens = iter(args)
    for arg in tokens:
        flag, inline, _ = arg.partition("=")
        if flag.replace("_", "-") in {"--fit-target", "-fitt", "--override-tensor", "-ot",
                                      "--n-cpu-ffn", "-ncffn"}:
            if not inline:
                next(tokens, None)
        else:
            cleaned.append(arg)
    return replace(
        intent, gpu_memory_mode="auto", gpu_layers=-1, n_cpu_moe=0,
        tensor_parallel=False, tensor_split=None, gpu_ids=None, gpu_ids_are_vulkan_ordinals=None,
        refuse_partial_gpu_fit=False, cpu_fallback=False, extra_args=tuple(cleaned) or None,
        n_parallel=1 if intent.n_parallel_from_default else intent.n_parallel,
    )


def report(placement, counts, unavailable):
    gpu = placement.get("gpu_mib") if placement else None
    if unavailable or gpu == 0 or (not gpu and counts and counts[0] == 0):
        raise RuntimeError(
            "NYX | No GGUF weights reached the GPU. Check the GPU backend, free VRAM "
            "or shorten the context. CPU-only load stopped."
        )
    layers = f"{counts[0]}/{counts[1]}" if counts else "unknown"
    if gpu is None:
        return f"NYX | GGUF GPU layers {layers}. Weight sizes unavailable. Check llama-server logs."
    return (f"NYX | GGUF GPU weights {gpu:.0f} MiB, host weights "
            f"{placement['host_mib']:.0f} MiB, GPU layers {layers}")
