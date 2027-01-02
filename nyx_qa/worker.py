"""One isolated process per measured revision. Never persist prompts or model output."""
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import threading
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

DRIVER = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DRIVER))
from nyx_qa.live import fingerprint
from nyx_qa.support import Blocked, save

STAGE = "initialization"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def visible(text):
    # Studio composes a cumulative reasoning prefix and final response.
    if text.startswith("<think>"):
        _, end, text = text.partition("</think>")
        if not end:
            return ""
    if any(tag in text for tag in ("<think>", "</think>", "<|channel>", "<channel|>", "<method_references>")):
        return ""
    return text.strip()


@contextmanager
def peaks(torch):
    import psutil
    process = psutil.Process()
    stop = threading.Event()
    data = {"ram_mib": 0, "vram_mib": 0}

    def measure():
        while True:
            rss = 0
            for child in [process, *process.children(recursive=True)]:
                try:
                    rss += child.memory_info().rss
                except psutil.Error:
                    continue
            free, total = torch.cuda.mem_get_info()
            data["ram_mib"] = max(data["ram_mib"], rss / 2**20)
            data["vram_mib"] = max(data["vram_mib"], (total - free) / 2**20)
            if stop.wait(.2):
                return

    thread = threading.Thread(target=measure, daemon=True)
    thread.start()
    try:
        yield data
    finally:
        stop.set()
        thread.join()
        if not min(data.values()):
            raise RuntimeError("Missing memory measurements")


async def measure(engine, cfg, case, assisted):
    from native_r4 import chat
    from r2 import turn
    from utils.account_context import OWNER, arun_as

    messages = [dict(role="user", content=case["prompt"])]
    cancel = threading.Event()
    result = dict(assisted=assisted, route="off", selected=[], read=[], included=[], channel="none",
                  read_ms=0., render_ms=0., decision_ms=0., accepted=False, attempts=0)
    select, read = chat.Selector.select, turn.read_method
    prepare, transport = chat.prepare_fitting, engine._stream_with_retry
    files = {}
    prepared = None

    def selection(self, request):
        value = select(self, request)
        decision = json.loads(value)
        result.update(route=decision["status"], selected=decision["method_ids"])
        return value

    def load(root, method):
        start = perf_counter()
        text = read(root, method)
        result["read_ms"] += (perf_counter() - start) * 1000
        files[method.id] = text
        result["read"].append(method.id)
        return text

    def fit(*args, **kwargs):
        nonlocal prepared
        start = perf_counter()
        prepared = prepare(*args, **kwargs)
        result.update(render_ms=(perf_counter() - start) * 1000, channel=prepared.channel)
        return prepared

    @contextmanager
    def observe(client, url, payload, *args, **kwargs):
        result["attempts"] += 1
        if prepared:
            if payload["messages"] != json.loads(prepared.wire)["messages"]:
                raise ValueError("Prepared payload did not reach transport")
            last = payload["messages"][-1]
            inserted = last.get("reasoning_content") or last.get("content") or ""
            result["included"] = [key for key, text in files.items() if inserted.count(text.strip()) == 1]
            result["context_tokens"] = prepared.tokens
        with transport(client, url, payload, *args, **kwargs) as response:
            result["accepted"] = response.status_code == 200
            yield response

    async def connected():
        return False

    start = perf_counter()
    hook = None
    if assisted:
        with patch.object(chat.Selector, "select", selection), patch.object(turn, "read_method", load):
            hook = await arun_as(OWNER, chat.bind(engine, messages, SimpleNamespace(is_disconnected=connected),
                                                  cancel, True))
        result["decision_ms"] = (perf_counter() - start) * 1000
    final = ""
    meta = {}
    with patch.object(chat, "prepare_fitting", fit), patch.object(engine, "_stream_with_retry", observe):
        for item in engine.generate_chat_completion(
            messages, max_tokens=cfg["max_tokens"], enable_thinking=True, nyx_chat_turn=hook,
            record_cut_thought=False, cancel_event=cancel, **cfg["sampling"]
        ):
            if isinstance(item, str) and item:
                result.setdefault("first_ms", (perf_counter() - start) * 1000)
                final = item
            elif isinstance(item, dict) and item.get("type") == "metadata":
                meta = item
    result["total_ms"] = (perf_counter() - start) * 1000
    usage = meta.get("usage") or {}
    timings = meta.get("timings") or {}
    result.setdefault("context_tokens", usage.get("prompt_tokens") or timings.get("prompt_n"))
    if not result.get("first_ms") or not result.get("context_tokens"):
        raise ValueError("No first token or prompt usage")
    result["tokens_per_second"] = timings.get("predicted_per_second") or (
        (usage.get("completion_tokens") or 0) * 1000 / max(1, result["total_ms"] - result["first_ms"]))
    result["correct"] = visible(final) == case["answer"]
    selected, included = result["selected"], result["included"]
    if assisted:
        route_ok = result["route"] in ("direct", "selected") and result["route"] == case.get("route", result["route"])
        delivery = (result["route"] == "direct" and not selected and not included and hook is None) or (
            result["route"] == "selected" and hook and included and included == selected[:len(included)])
    else:
        route_ok, delivery = result["route"] == "off", not selected and not included
    expected = case.get("required_methods", []) if assisted else []
    result["valid"] = bool(route_ok and delivery and selected == result["read"] and set(expected) <= set(included)
                           and result["accepted"] and result["attempts"] == 1 and meta.get("finish_reason") == "stop")
    return result


async def run(root, cfg):
    global STAGE
    sys.path[:0] = [str(root), str(root / "studio/backend")]
    home = Path(os.environ["HOME"])
    studio = home / ".unsloth/studio"
    studio.mkdir(parents=True)
    model, server, cp = (Path(cfg[key]) for key in ("model", "server", "checkpoint"))
    os.environ.update(UNSLOTH_HOME=str(studio.parent), UNSLOTH_STUDIO_HOME=str(studio), STUDIO_HOME=str(studio),
                      UNSLOTH_DISABLE_UPDATE_CHECK="1", NYX_STUDIO_ROOT=str(root), NYX_STANDALONE="1",
                      NYX_CHAT="1", NYX_METHOD_REPO=cfg["library"], NYX_R4_NATIVE="1", NYX_R4_MODE="description",
                      NYX_GGUF_MAX_VRAM="1", NYX_MODEL_DIRECTORY=str(model.parent),
                      NYX_INITIAL_DECISION="clef-ft:" + cp.name, UNSLOTH_SYSTEMONE_MODEL=str(cp),
                      UNSLOTH_SYSTEMONE_DEVICE="gpu", LLAMA_SERVER_PATH=str(server),
                      PYTHONPATH=os.pathsep.join(map(str, sys.path[:2])))
    STAGE = "CUDA probe"
    import torch
    if not torch.cuda.is_available() or (torch.ones(4, device="cuda") + 1).sum().item() != 8:
        raise Blocked("PyTorch CUDA kernel unavailable.")
    probe = subprocess.run([server, "--list-devices"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=45)
    if probe.returncode or not re.search(rb"(?m)^\s*CUDA\d+:\s+\S", probe.stdout):
        raise Blocked("Selected llama-server did not list a CUDA device.")
    STAGE = "local Decision checkpoint"
    from core.inference.llama_cpp import LlamaCppBackend, GgufLoadIntent
    from routes import systemone as api
    from native_r4 import chat, shadow
    from r2.turn import catalog_hash
    from standalone.install import CLEF
    from utils import systemone_settings
    from utils.account_context import OWNER, bind_account, reset_account
    import r2.studio
    for module in (api, chat, shadow, r2.studio, sys.modules[LlamaCppBackend.__module__]):
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise Blocked("Live imports did not come from the requested source snapshot.")
    owner = bind_account(OWNER)
    checkpoint = api.catalog.default_checkpoint()
    if (not systemone_settings.get_enabled() or not isinstance(checkpoint, api.catalog.Checkpoint)
            or Path(checkpoint.source).resolve() != cp or checkpoint.layout != "clef"):
        raise Blocked("Local Decision checkpoint unavailable. No external provider was used.")
    _, methods = chat.catalog_files(cfg["library"])
    engine = LlamaCppBackend(manages_processes=False)
    rows = []
    try:
        STAGE = "GGUF load"
        start = perf_counter()
        engine.load_model(GgufLoadIntent(model_identifier=model.stem, gguf_path=str(model),
                                         n_ctx=cfg["context"], disable_vision=True))
        load_ms = (perf_counter() - start) * 1000
        if not engine.is_loaded or engine.gpu_backend_unavailable or not (
                (engine.gpu_weights_mib or 0) > 0 or (engine.offloaded_layers or 0) > 0):
            raise Blocked("No verified GGUF GPU placement.")
        template = engine.chat_template_override or engine.chat_template
        if not template:
            raise Blocked("Loaded model did not expose its template.")
        identity = dict(model=fingerprint(model), server=sha(server.read_bytes()), library=shadow.REV,
                        catalog=catalog_hash(methods), template=sha(template.encode()),
                        checkpoint=[fingerprint(cp / file) for file in CLEF],
                        gpu=torch.cuda.get_device_name(), cuda=torch.version.cuda, torch=str(torch.__version__),
                        runtime=sys.version.split()[0], context=engine.context_length, sampling=cfg["sampling"],
                        max_tokens=cfg["max_tokens"], repeats=cfg["repeats"],
                        cases=sha(json.dumps(cfg["cases"], sort_keys=True).encode()))
        for repeat in range(cfg["repeats"]):
            for index, case in enumerate(cfg["cases"]):
                for assisted in (False, True) if repeat % 2 == 0 else (True, False):
                    STAGE = f"case {index}, assisted={assisted}"
                    with peaks(torch) as memory:
                        row = await measure(engine, cfg, case, assisted)
                    row.update(memory, case=index, phase="first" if repeat == 0 else "warm")
                    rows.append(row)
        if identity["model"] != fingerprint(model) or identity["checkpoint"] != [fingerprint(cp / f) for f in CLEF]:
            raise Blocked("The model or checkpoint changed during testing.")
        return dict(identity=identity, load_ms=load_ms, rows=rows)
    finally:
        engine.unload_model()
        reset_account(owner)


if __name__ == "__main__":
    source, request, response = map(Path, sys.argv[1:])
    try:
        output = asyncio.run(run(source, json.loads(request.read_bytes())))
    except Blocked as exc:
        output = {"blocked": str(exc)}
    except Exception as exc:
        output = {"error": type(exc).__name__, "stage": STAGE}
    save(response, output)
    sys.exit(int("error" in output or "blocked" in output))
