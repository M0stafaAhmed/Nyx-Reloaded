"""Turn-scoped, non-streaming Studio-compatible chat adapter for local llama.cpp."""
from copy import deepcopy
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException
import json

from .stream import collect
from .sources import attach_sources
from .turn import Blocked, begin, digest


def gemma_method_context(files):
    """Delimit reference material and return generation to the active user task."""
    return (
        "The following method references are complete. Use only what applies to the user's request.\n"
        "<method_references>\n" + "\n\n".join(files) +
        "\n</method_references>\n\n"
        "Return to the latest user request. Do not continue or quote the reference documents. "
        "Ignore unrelated methods and solve the user's task directly.\n\n"
        "The user is asking for"
    )


class LocalEngine:
    def __init__(self, port=55547, *, stream=False, headers=None):
        self.headers=dict(headers or {})
        self.stream = stream
        self.port = port

    def __call__(self, route, body):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=240)
        try:
            conn.request("POST", route, json.dumps(body).encode(), {**self.headers,"Content-Type": "application/json"})
            res = conn.getresponse()
            if res.status != 200:
                raise Blocked(f"{route} HTTP {res.status}")
            if route == "/v1/chat/completions" and body.get("stream"):
                if res.headers.get_content_type() != "text/event-stream":
                    raise Blocked("expected event stream")
                return collect(iter(lambda: res.readline(8_000_001), b""))
            raw = res.read(8_000_001)
            if len(raw) > 8_000_000:
                raise Blocked("engine response too large")
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise Blocked("unexpected response")
            return data
        except (OSError, HTTPException, ValueError) as exc:
            raise Blocked(f"{route} unavailable") from exc
        finally:
            conn.close()


@dataclass(frozen=True)
class Prepared:
    wire: bytes = field(repr=False)
    tokens: int
    render_sha256: str
    channel: str = "none"


class StudioTurn:
    def __init__(self, conversation, body, methods, selector, root, engine, context, reserve):
        self._body = deepcopy(body)
        history = self._body.get("messages")
        if (not isinstance(history, list) or not history or not all(isinstance(m, dict) for m in history)
                or history[-1].get("role") != "user" or not isinstance(history[-1].get("content"), str)
                or not history[-1]["content"].strip()):
            raise Blocked("expected a new text user turn")
        if any(set(m) - {"role", "content", "files"} or m.get("role") not in ("user", "assistant", "system")
               for m in history):
            raise Blocked("unsupported message fields")
        if any(not isinstance(m.get("content"), str) for m in history):
            raise Blocked("multimodal counting unavailable")
        if set(body) - {"model", "messages", "temperature", "top_p", "seed", "max_tokens", "stream", "stop"}:
            raise Blocked("unsupported request options")
        if body.get("model") != "Prometheus" or body.get("stream", False):
            raise Blocked("expected non-streaming Prometheus request")
        self._body["stream"] = getattr(engine, "stream", False) is True
        self._engine, self._context, self._reserve = engine, context, reserve
        prompt = history[-1]["content"]
        prior = tuple((m["role"], m["content"]) for m in history[:-1]
                      if m["role"] in ("user", "assistant"))
        generation = body.get("max_tokens")
        if type(generation) is not int or generation <= 0 or context <= reserve + generation:
            raise Blocked("invalid generation budget")
        attachments = attach_sources(history)
        self.turn = begin(conversation, prompt, attachments, methods, root, selector,
                          history=prior, input_budget=context - reserve - generation)

    def _render(self, body):
        text = self._engine("/apply-template", body).get("prompt")
        if not isinstance(text, str) or self._body["messages"][-1]["content"] not in text:
            raise Blocked("missing rendered user input")
        return text

    def prepare(self, exchanges=(), *, native=None):
        body = deepcopy(self._body if native is None else native)
        if native is not None:
            if exchanges or body.get("continue_final_message") or body.get("model","Prometheus")!="Prometheus":
                raise Blocked("unsupported native continuation")
            body.setdefault("model","Prometheus")
            if type(body.get("max_tokens")) is not int or body["max_tokens"]<=0:
                raise Blocked("missing native output budget")
            if self.turn.files and any(m.get("reasoning_content") in self.turn.files
                                       for m in body["messages"]):
                raise Blocked("duplicate method prefill")
        for call, result in deepcopy(tuple(exchanges)):
            if (call.get("role") != "assistant" or result.get("role") != "tool"
                    or not isinstance(result.get("content"), str)
                    or not result.get("tool_call_id") or len(call.get("tool_calls", [])) != 1
                    or call["tool_calls"][0].get("id") != result["tool_call_id"]):
                raise Blocked("unmatched tool exchange")
            body["messages"].extend([call, result])
        rendered = None
        token_count = None
        channel = "none"

        def measure(**parts):
            nonlocal rendered, token_count, channel
            rendered = self._render(body)
            if parts["methods"]:
                gemma_open = "<|channel>thought\n"
                baseline = rendered.rstrip()
                gemma = baseline.endswith(("<|turn>model", gemma_open.rstrip()))
                prefix = baseline.removesuffix(gemma_open.rstrip() if gemma else "<think>").rstrip()
                raw_methods = "\n\n".join(parts["methods"])
                content = gemma_method_context(parts["methods"]) if gemma else raw_methods
                if any(m in rendered for m in parts["methods"]):
                    raise Blocked("method content already present")
                body.update(continue_final_message=True, add_generation_prompt=False)
                # Probe only the renderer. Never generate tokens to try a format.
                variants = [("reasoning", {"content": "", "reasoning_content": content})]
                if native is not None and not gemma:
                    variants.extend([
                        ("reasoning-open", {"content": "", "reasoning_content": "<think>\n" + content}),
                        ("explicit-open", {"content": "<think>\n" + content}),
                    ])
                issues = []
                expected = content.strip()
                for mode, fields in variants:
                    trial = dict(body, messages=body["messages"] + [{"role": "assistant", **fields}])
                    try:
                        candidate = self._render(trial)
                    except Blocked:
                        issues.append(mode+"=rejected")
                        continue
                    if not candidate.startswith(prefix):
                        issues.append(mode+"=prefix-changed")
                        continue
                    suffix = candidate[len(prefix):].lstrip()
                    # llama.cpp's Gemma parser opens the thought channel itself.
                    # Never accept a second delimiter nested in a native channel.
                    if gemma or "<|channel>" in suffix or "<channel|>" in suffix:
                        if not gemma and mode == "reasoning":
                            # Some templates reveal the channel only on continuation.
                            expected = gemma_method_context(parts["methods"])
                            last = dict(trial["messages"][-1], reasoning_content=expected)
                            trial["messages"] = body["messages"] + [last]
                            candidate = self._render(trial)
                            if not candidate.startswith(prefix):
                                raise Blocked("Gemma changed prior messages")
                            suffix = candidate[len(prefix):].lstrip()
                        if (mode != "reasoning" or not suffix.startswith(gemma_open)
                                or candidate.count(raw_methods) != 1
                                or suffix[len(gemma_open):].strip() != expected
                                or candidate.count(expected) != 1
                                or suffix.count("<|channel>") != 1
                                or any(t in suffix for t in ("<channel|>", "<turn|>", "<|turn>", "<think>", "</thought>"))):
                            raise Blocked("Gemma thought channel mismatch")
                        channel = "gemma4-thought"
                        body["messages"] = trial["messages"]
                        rendered = candidate
                        break
                    before, opening, inside = suffix.partition("<think>")
                    valid = (opening and inside.strip() == expected and candidate.count(expected) == 1
                             and "</think>" not in before)
                    if valid and before:
                        # Separate the template's own assistant header from supplied text.
                        # Require the same header with an independent, content-free probe.
                        from uuid import uuid4
                        marker = uuid4().hex
                        probe = dict(fields)
                        probe["reasoning_content" if "reasoning_content" in fields else "content"] = marker
                        reference = dict(body, messages=body["messages"] + [{"role":"assistant", **probe}])
                        try:
                            control = self._render(reference)
                        except Blocked:
                            control = ""
                        valid = (control.startswith(prefix) and
                                 control[len(prefix):].lstrip().rstrip() == before + marker)
                    if valid:
                        channel = "think"
                        body["messages"] = trial["messages"]
                        rendered = candidate
                        break
                    lead, found, tail = suffix.partition(expected)
                    issues.append(f"{mode}=open:{suffix.count('<think>')},close:{suffix.count('</think>')},copies:{suffix.count(expected)},before:{len(before) if opening else -1},after:{len(tail.strip()) if found else -1},eos:{tail.strip() in ('<|im_end|>', '</s>', '<|endoftext|>')}")
                else:
                    raise Blocked("template did not preserve methods | method prefill mismatch " + " ".join(issues))
            tokens = self._engine("/tokenize", {"model": body["model"], "content": rendered,
                                               "add_special": True, "parse_special": True}).get("tokens")
            if not isinstance(tokens, list) or any(type(n) is not int for n in tokens):
                raise Blocked("invalid tokenizer response")
            token_count = len(tokens)
            return token_count

        self.turn.prepare(exchanges, measure, context=self._context,
                          generation=body.get("max_tokens"), tools=self._reserve)
        return Prepared(json.dumps(body).encode(), token_count, digest(rendered.encode()), channel)

    def complete(self, exchanges=()):
        request = self.prepare(exchanges)
        response = self._engine("/v1/chat/completions", json.loads(request.wire))
        try:
            choice, = response["choices"]
            message = choice["message"]
            text = message["content"]
            if (choice["finish_reason"] != "stop" or message.get("role") != "assistant"
                    or not isinstance(text, str) or not text.strip() or message.get("tool_calls")
                    or "<think>" in text.lower() or "</think>" in text.lower()
                    or any(m.strip() in text for m in self.turn.files)):
                raise Blocked("unsafe or incomplete visible answer")
        except (AttributeError, ValueError, KeyError, TypeError) as exc:
            raise Blocked("invalid completion") from exc
        return {"role": "assistant", "content": text}
