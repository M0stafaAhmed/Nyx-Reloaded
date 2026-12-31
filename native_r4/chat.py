"""Request-local Studio chat integration. No listener, alias mutation or saved prompt edits."""
import asyncio
from functools import lru_cache
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from copy import copy
from dataclasses import replace

from native_r4.shadow import HERE, ROUTE, Selector, inventory, method_question, prep
from r2.studio import StudioTurn
from r2.decision import Blocked, Halt
from r2.turn import ContextOverflow, digest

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


class TooLong(Blocked):
    pass


def _encoder_config(checkpoint):
    folder = Path(checkpoint.source)
    config = folder/"config.json"
    if checkpoint.layout != "clef" or not config.is_file():
        return
    cfg = json.loads(config.read_bytes())
    if cfg.get("model_type") != "xlm-roberta":
        return
    limit = int(cfg["max_position_embeddings"]) - int(cfg.get("pad_token_id",1)) - 1
    return limit, str(folder), config.stat().st_mtime_ns


def check_length(checkpoint, state, questions):
    settings = _encoder_config(checkpoint)
    if settings is None:
        return
    limit, source, stamp = settings
    with _encoder_lock:
        encode, tokenizer = encoder(source, stamp)
        try:
            item = encode(tokenizer, {"state":state,"questions":questions}, max_length=limit+1)
        except ValueError as exc:
            if "schema requires" in str(exc):
                raise TooLong("question exceeds encoder capacity") from exc
            raise
        if len(item.input_ids)>limit:
            raise TooLong("encoder length exceeded")


def compact_question(checkpoint, state, method):
    """Keep the training wrapper and a verified description, even on overflow."""
    sentences = re.split(r"(?<=[.?!])\s+", method.scope)
    # A longer scope may contain only one sentence. Fall back to a word
    # boundary inside it, never to the title or to a rewritten question.
    words = sentences[0].split()
    candidates = (" ".join(sentences[:n]) for n in range(len(sentences)-1, 0, -1))
    prefixes = (" ".join(words[:n]) for n in range(len(words)-1, 0, -1))
    for choices in (candidates, prefixes):
        for scope in choices:
            if not scope.startswith(method.title + ": "):
                break
            questions = {method.id: method_question(scope)}
            try:
                check_length(checkpoint, state, questions)
                return questions
            except TooLong:
                continue
    raise TooLong("no encoder room for method description")


def _window_spans(text, capacity, count):
    """Slice the original string, never decode token IDs back into user text."""
    start = 0
    covered = 0
    while covered < len(text):
        # Bound each probe even for a large paste. Verify every candidate in
        # isolation because tokenization can change at a new left boundary.
        hi = min(len(text), start + 8 * capacity)
        lo = hi if count(text[start:hi]) <= capacity else start
        while lo < hi:
            end = (lo + hi + 1) // 2
            if count(text[start:end]) <= capacity:
                lo = end
            else:
                hi = end - 1
        if lo <= covered:
            if start < covered:
                start = covered
                continue
            raise TooLong("no room for a text segment")
        end = lo
        if end < len(text):
            # Prefer paragraph, sentence or word edges. Recheck after cutting.
            floor = max(covered + 1, start + (end - start) * 3 // 4)
            for marker in ("\n", ". ", "。", "؟", " "):
                cut = text.rfind(marker, floor, end)
                if cut >= floor and count(text[start:cut + len(marker)]) <= capacity:
                    end = cut + len(marker)
                    break
        yield start, end
        # A small overlap preserves requests crossing a boundary. Always advance.
        start = end - min(96, (end - start) // 6)
        covered = end


def route_plan(checkpoint, prompt, titles, cancelled):
    """Keep the trained route schema and fit only the decision copy to this checkpoint."""
    settings = _encoder_config(checkpoint)
    if settings is None:
        return (prompt,), (prompt,)
    limit, source, stamp = settings
    with _encoder_lock:
        encode, tokenizer = encoder(source, stamp)

    def guard():
        if cancelled():
            raise Blocked("cancelled")

    def capacity(questions):
        guard()
        # Clef encodes state separately from the fixed prefix, schema and suffix.
        with _encoder_lock:
            fixed = encode(tokenizer, {"state":"", "questions":questions}, max_length=limit)
        return limit - len(fixed.input_ids)

    def count(text):
        guard()
        with _encoder_lock:
            return len(tokenizer(text, add_special_tokens=False, truncation=False, verbose=False).input_ids)

    route_room = capacity({"route": ROUTE})
    size = count(prompt)
    # Split the space left after the longest title and the real schema
    # between request text and method evidence. A title is only a sizing
    # probe, never a question sent to the classifier.
    method_room = min((capacity({k: method_question(v)}) for k, v in titles.items()),
                      default=route_room) // 2
    if min(route_room, method_room) < 1:
        raise TooLong("no encoder capacity after schema")
    def parts(text, room):
        if count(text) <= room:
            return (text,)
        return tuple(text[a:b] for a, b in _window_spans(text, room, count))
    routes = parts(prompt, route_room)
    # Keep short turns together. For a long request, separate its paragraphs
    # so a requirement near the end can be judged in its own context.
    def paragraphs():
        if size <= method_room:
            yield prompt
            return
        # Coalesce adjacent tiny list items instead of scanning the catalog
        # for each line. Use original string offsets, including CRLF.
        start = 0
        for separator in re.finditer(r"(?:\r?\n[ \t]*){2,}", prompt):
            block = prompt[start:separator.start()]
            if block.strip() and count(block) < method_room // 8:
                continue
            if block.strip():
                yield block
            start = separator.end()
        if prompt[start:].strip():
            yield prompt[start:]
    methods = tuple(part for block in paragraphs() for part in parts(block, method_room))
    if len(routes) > 1 or len(methods) > 1:
        print(f"NYX | route windows={len(routes)} | method windows={len(methods)} "
              f"| encoder limit={limit} | method state budget={method_room}", flush=True)
    return routes, methods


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


def prepare_fitting(turn, body, cancel):
    """Keep complete references in score order, counting actual native renders."""
    try:
        return turn.prepare(native=body)
    except ContextOverflow as overflow:
        current = turn.turn
        lo, hi = 1, len(current.files) - 1
        fitted = None
        while lo <= hi:
            if cancel and cancel.is_set():
                raise RuntimeError("NYX request cancelled")
            count = (lo + hi) // 2
            trial = copy(turn)
            decision = replace(current.decision, ids=current.decision.ids[:count])
            trial.turn = replace(current, decision=decision, selected=current.selected[:count],
                                 files=current.files[:count])
            try:
                fitted = trial.prepare(native=body)
                lo = count + 1
            except ContextOverflow:
                hi = count - 1
        if fitted is None:
            raise overflow
        print(f"NYX | context fit | complete methods={hi}/{len(current.files)} "
              f"| included={','.join(current.decision.ids[:hi])}", flush=True)
        return fitted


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
        prepared = prepare_fitting(turn, body, cancel)
        proposed = json.loads(prepared.wire)
        result = dict(payload, messages=proposed["messages"],
                      continue_final_message=True, add_generation_prompt=False)
        if type(original) is int and original >= turn._context:
            result["max_tokens"] = turn._context - prepared.tokens
        print(f"NYX | prefill verified | tokens={prepared.tokens} sha256={prepared.render_sha256} channel={prepared.channel}",flush=True)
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

        stage = "route"
        key = "route"
        by_id = {m.id:m for m in methods}
        compact_calls = 0

        async def decide(state,questions):
            nonlocal stage
            stage = "question validation"
            parsed = {k:api.QuestionIn.model_validate(v) for k,v in questions.items()}
            stage = "Decision API"
            deadline = loop.time() + 150
            while True:
                if stop.is_set() or cancel.is_set():
                    raise asyncio.CancelledError
                try:
                    return await api._decide(checkpoint,state,parsed)
                except Exception as exc:
                    detail = getattr(exc,"detail",None)
                    kind = detail.get("error_type") if isinstance(detail,dict) else None
                    if (getattr(exc,"status_code",None),kind) not in (
                        (503,"model_loading"),(529,"overloaded")
                    ):
                        raise
                    delay = max(1,int((getattr(exc,"headers",None) or {}).get("Retry-After",2)))
                    if loop.time()+delay >= deadline:
                        raise
                    print(f"NYX | {checkpoint.name} | {kind} | retry in {delay}s",flush=True)
                    await asyncio.sleep(delay)

        def ask(path, body):
            nonlocal stage, key, compact_calls
            key, = body["questions"]
            stage = "encoder"
            if cancel.is_set() or stop.is_set():
                raise Blocked("cancelled")
            try:
                check_length(checkpoint,body["state"],body["questions"])
            except TooLong:
                if key not in by_id:
                    raise
                body["questions"] = compact_question(checkpoint,body["state"],by_id[key])
                compact_calls += 1
            future = asyncio.run_coroutine_threadsafe(decide(body["state"],body["questions"]),loop)
            try:
                result = future.result(timeout=180)
                stage = "response"
                if key == "route":
                    route = result.get("answers",{}).get(key,{}).get("choice")
                    if route in ("direct","selected","uncertain","incomplete"):
                        print(f"NYX | {checkpoint.name} | route={route}",flush=True)
                return result
            finally:
                if not future.done():
                    future.cancel()

        def select():
            def plan(text):
                nonlocal stage
                stage = "encoder"
                return route_plan(checkpoint, text, {m.id:m.title for m in methods},
                                  lambda: cancel.is_set() or stop.is_set())
            selector = Selector(ask,checkpoint.name,methods,digest(checkpoint.source.encode()), plan=plan)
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
            # A disconnect can race with a failed worker between window calls.
            # Collect its exception without replacing the caller's cancellation.
            await asyncio.gather(task, return_exceptions=True)
        if compact_calls:
            print(f"NYX | shortened descriptions={compact_calls}", flush=True)
        print("NYX |",checkpoint.name,"|",turn.turn.decision.status,"|",",".join(turn.turn.decision.ids),flush=True)
        if not turn.turn.files:
            return None
        def apply(engine,payload,event):
            # A fresh render object per attempt avoids cross-choice mutation.
            return dispatch(copy(turn),engine,payload,event)
        return apply
    except Halt as exc:
        reason = exc.status+" / "+exc.reason
        cause = exc.__context__
        if cause is not None and exc.reason in ("service_error","timeout"):
            reason += f" | {checkpoint.name} | {key} | {stage} | {type(cause).__name__}"
            detail = getattr(cause,"detail",None)
            if isinstance(detail,dict):
                reason += f" | HTTP {getattr(cause,'status_code','?')} {detail.get('error_type')}"
                # Only log fixed diagnoses. API messages can contain private request data.
                if getattr(cause,"status_code",None) == 400 and detail.get("error_type") == "api_usage_error":
                    msg = detail.get("message")
                    if msg and msg == getattr(api.catalog,"CLEF_NEEDS_GPU",None):
                        reason += " | Clef requires GPU access from PyTorch"
                    elif isinstance(msg,str) and msg.endswith("Set the Decision API runtime to Auto or PyTorch."):
                        reason += " | Decision runtime mismatch: select Auto or PyTorch"
            if isinstance(cause,Blocked):
                reason += " | "+str(cause)
            elif "device-side assert" in str(cause):
                reason += " | CUDA device-side assert"
            elif "out of memory" in str(cause).lower():
                reason += " | out of memory"
            elif cause.__traceback__:
                tb = cause.__traceback__
                while tb.tb_next:
                    tb = tb.tb_next
                reason += f" | {Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}"
        warn(reason)
    except Exception as exc:
        warn(type(exc).__name__)
    finally:
        stop.set()
    return None
