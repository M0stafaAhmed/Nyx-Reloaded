"""Run the actual GGUF planner with synthetic VRAM and captured llama-server output."""
from dataclasses import replace

import pytest

from core.inference import nyx_cuda
from core.inference.llama_cpp import GgufLoadIntent, LlamaCppBackend
from tests.test_llama_cpp_placement import _backend_non_vulkan, _launch


def test_vram_priority_is_scoped_to_the_gguf_directory(tmp_path, monkeypatch):
    path = tmp_path / "My Model.GGUF"
    path.touch()
    monkeypatch.setenv("NYX_MODEL_DIRECTORY", str(tmp_path))
    intent = GgufLoadIntent("local", gguf_path=str(path), n_parallel=2, n_ctx=8192,
                            gpu_memory_mode="manual", gpu_layers=0, gpu_ids=(1,),
                            extra_args=("--fit-target", "4096", "--device=none", "--no-warmup"))
    monkeypatch.delenv("NYX_GGUF_MAX_VRAM", raising=False)
    assert not nyx_cuda.managed(intent)
    monkeypatch.setenv("NYX_GGUF_MAX_VRAM", "1")
    assert nyx_cuda.managed(intent)
    assert not nyx_cuda.managed(replace(intent, gguf_path="Other.gguf"))
    other = tmp_path / "elsewhere" / path.name
    other.parent.mkdir()
    other.touch()
    assert not nyx_cuda.managed(replace(intent, gguf_path=str(other)))
    assert not nyx_cuda.managed(replace(intent, gguf_path=str(tmp_path / "missing.gguf")))
    auto = nyx_cuda.auto_intent(intent)
    assert auto.gpu_memory_mode == "auto" and auto.gpu_layers == -1 and auto.gpu_ids is None
    assert auto.n_parallel == 2 and auto.n_ctx == 8192
    assert auto.extra_args == ("--no-warmup",)
    assert intent.gpu_layers == 0 and auto == nyx_cuda.auto_intent(auto)


@pytest.mark.parametrize("gpu", [True, False])
def test_gguf_over_12gb_uses_fit_or_stops(tmp_path, monkeypatch, capsys, gpu):
    monkeypatch.setenv("NYX_GGUF_MAX_VRAM", "1")
    monkeypatch.setattr(LlamaCppBackend, "_total_system_memory_mib", staticmethod(lambda: 32768))
    monkeypatch.setattr(LlamaCppBackend, "_available_system_memory_mib", staticmethod(lambda: 22000))
    backend, gguf = _backend_non_vulkan(tmp_path, memory=[(0, 10850, 12288)])
    monkeypatch.setenv("NYX_MODEL_DIRECTORY", str(gguf.parent))
    backend._get_gguf_size_bytes = lambda path: 14439363584
    backend._gguf_read_bytes = lambda path, **kwargs: 14439363584

    def health(timeout, **kwargs):
        backend._stdout_lines.extend([
            "ggml_cuda_init: found 1 CUDA devices:",
            "Device 0: NVIDIA GeForce RTX 5070, compute capability 12.0, VMM: yes",
            f"load_tensors: offloaded {27 if gpu else 0}/41 layers to GPU",
            f"load_tensors: CUDA0 model buffer size = {9380 if gpu else 0}.00 MiB",
            "load_tensors: CPU_Mapped model buffer size = 13770.00 MiB",
        ])
        return True

    backend._wait_for_health = health
    args = dict(n_ctx=8192, n_parallel=4, n_parallel_from_default=True,
                gpu_memory_mode="manual", gpu_layers=0,
                extra_args=["--device", "none", "-ngl", "0", "--fit", "off"])
    if not gpu:
        with pytest.raises(RuntimeError, match="CPU-only load stopped"):
            _launch(backend, gguf, **args)
        assert not backend._healthy and backend._process is None
        return
    command = _launch(backend, gguf, **args)["cmd"]
    assert command[command.index("--fit") + 1] == "on"
    assert command[command.index("--parallel") + 1] == "1"
    assert "none" not in command and "-ngl" not in command
    assert backend._vram_fraction_launched == 1.0
    assert backend._weight_placement["host_mib"] < 4500
    assert "GPU layers 27/41" in capsys.readouterr().out
