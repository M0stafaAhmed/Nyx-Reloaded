"""Request-local Studio chat integration. No listener, alias mutation or saved prompt edits."""
import asyncio
from functools import lru_cache
import importlib.util
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading
from copy import copy

from native_r4.shadow import HERE, Selector, inventory, prep
from r2.studio import StudioTurn
from r2.decision import Blocked, Halt
from r2.turn import digest

log = logging.getLogger("nyx.chat")


@lru_cache(maxsize=1)
def catalog_files(repo):
    titles, _ = prep.registry_snapshot(HERE/"nyx_catalog.json")
    scopes, _ = prep.descriptions(HERE/"methods.json", titles)
    cache = tempfile.TemporaryDirectory(prefix="nyx-turn-")
    return cache, inventory(Path(repo), Path(cache.name), scopes)


@lru_cache(maxsize=2)
def encoder(source, stamp):
    # Use the same serializer as Studio. Avoid importing the Unsloth GPU stack in the web process.
    from transformers import AutoTokenizer
    vendor = Path(os.environ["NYX_STUDIO_ROOT"])/"unsloth/_vendor/clef/joint_schema_model.py"
    spec = importlib.util.spec_from_file_location("_nyx_clef_schema",vendor)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    tokenizer = AutoTokenizer.from_pretrained(source, local_files_only=True, trust_remote_code=False)
    return module.encode_record, tokenizer


_encoder_lock = threading.Lock()


def check_length(checkpoint, state, questions):
    folder = Path(checkpoint.source)
    config = folder/"config.json"
    if checkpoint.layout != "clef" or not config.is_file():
        return
    cfg = json.loads(config.read_bytes())
    if cfg.get("model_type") != "xlm-roberta":
        return
    limit = int(cfg["max_position_embeddings"]) - int(cfg.get("pad_token_id",1)) - 1
    with _encoder_lock:
        encode, tokenizer = encoder(str(folder),config.stat().st_mtime_ns)
        item = encode(tokenizer, {"state":state,"questions":questions}, max_length=limit+1)
        if len(item.input_ids)>limit:
            raise Blocked("encoder length exceeded")


def prompt_text(messages):
    last = messages[-1]
    if last.get("role") != "user":
        return ""
    content = last.get("content")
    if isinstance(content,list):
        content = "\n".join(p["text"] for p in content if p.get("type")=="text")
    return content if isinstance(content,str) else ""


def warn(reason):
    log.warning("NYX | unassisted | %s",reason)


def dispatch(turn, backend, payload, cancel):
    """Apply to Studio's final private payload only. Continuations already contain the prefix."""
    if cancel and cancel.is_set():
        raise RuntimeError("NYX request cancelled")
    if payload.get("continue_final_message"):
        return payload
    try:
        if (payload.get("chat_template_kwargs") or {}).get("enable_thinking") is False:
            warn("thinking disabled")
            return payload
        def render(route, body):
            response = backend._llama_post_json(route, body)
            if response is None:
                raise Blocked("engine rejected "+route)
            return response
        turn._engine = render
        turn._context = backend.context_length
        # Keep Studio's unlimited-generation sentinel on the actual wire.
        original = payload.get("max_tokens")
        budget = original if type(original) is int and 0 < original < turn._context else 1
        body = dict(payload, max_tokens=budget)
        prepared = turn.prepare(native=body)
        proposed = json.loads(prepared.wire)
        result = dict(payload, messages=proposed["messages"],
                      continue_final_message=True, add_generation_prompt=False)
        if type(original) is int and original >= turn._context:
            result["max_tokens"] = turn._context - prepared.tokens
        print(f"NYX | prefill verified | tokens={prepared.tokens} sha256={prepared.render_sha256}",flush=True)
    except Exception as exc:
        warn(str(exc) if isinstance(exc,Blocked) else type(exc).__name__)
        result = payload
    if cancel and cancel.is_set():
        raise RuntimeError("NYX request cancelled")
    return result


async def bind(backend, messages, request, cancel, thinking):
    """Freeze the Studio-selected local Decision API instance for this request only."""
    if os.getenv("NYX_CHAT")!="1" or thinking is False:
        return None
    stop = threading.Event()
    try:
        from routes import systemone as api
        from utils.account_context import is_owner_context
        from utils import systemone_settings
        if not is_owner_context():
            return None
        if not await asyncio.to_thread(systemone_settings.get_enabled):
            warn("Decision API disabled")
            return None
        prompt = prompt_text(messages)
        if not prompt.strip():
            return None
        checkpoint = await asyncio.to_thread(api.catalog.default_checkpoint)
        if not isinstance(checkpoint,api.catalog.Checkpoint):
            warn("external decision provider not sent local chat")
            return None
        try:
            cache, methods = await asyncio.to_thread(catalog_files,os.environ["NYX_METHOD_REPO"])
        except Exception as exc:
            warn("AI-Thinking catalog unavailable: "+type(exc).__name__)
            return None
        loop = asyncio.get_running_loop()

        async def decide(state,questions):
            if stop.is_set() or cancel.is_set():
                raise asyncio.CancelledError
            return await api._decide(checkpoint,state,
                {k:api.QuestionIn.model_validate(v) for k,v in questions.items()})

        def ask(path, body):
            if cancel.is_set() or stop.is_set():
                raise Blocked("cancelled")
            check_length(checkpoint,body["state"],body["questions"])
            future = asyncio.run_coroutine_threadsafe(decide(body["state"],body["questions"]),loop)
            try:
                return future.result(timeout=180)
            finally:
                if not future.done():
                    future.cancel()

        def select():
            selector = Selector(ask,checkpoint.name,methods,digest(checkpoint.source.encode()))
            # Studio retains its complete native history. This copy supplies only the new text to the router.
            body = dict(model="Prometheus",messages=[dict(role="user",content=prompt)],max_tokens=1)
            return StudioTurn("studio",body,methods,selector,cache.name,None,backend.context_length,0)

        task = asyncio.create_task(asyncio.to_thread(select))
        try:
            while not task.done():
                await asyncio.wait([task],timeout=0.25)
                if cancel.is_set() or await request.is_disconnected():
                    cancel.set()
                    raise asyncio.CancelledError
            turn = task.result()
        finally:
            stop.set()
            if not task.done():
                task.cancel()
        print("NYX |",checkpoint.name,"|",turn.turn.decision.status,"|",",".join(turn.turn.decision.ids),flush=True)
        if not turn.turn.files:
            return None
        def apply(engine,payload,event):
            # A fresh render object per attempt avoids cross-choice mutation.
            return dispatch(copy(turn),engine,payload,event)
        return apply
    except Halt as exc:
        warn(exc.status+" / "+exc.reason)
    except Exception as exc:
        warn(type(exc).__name__)
    finally:
        stop.set()
    return None
