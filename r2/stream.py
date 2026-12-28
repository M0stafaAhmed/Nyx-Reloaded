"""Collect one OpenAI-compatible SSE answer without publishing unverified partials."""
import json

from .turn import Blocked


def collect(lines, limit=8_000_000):
    remaining = limit
    visible = []
    stopped = False
    for raw in lines:
        remaining -= len(raw)
        if remaining < 0:
            raise Blocked("stream exceeds response budget")
        line = raw.strip()
        if not line or line.startswith(b":"):
            continue
        if not line.startswith(b"data:"):
            raise Blocked("unsupported stream event")
        data = line[5:].strip()
        if data == b"[DONE]":
            if stopped and visible:
                return {"choices":[{"finish_reason":"stop", "message":{
                    "role":"assistant", "content":"".join(visible)}}]}
            raise Blocked("stream stopped without a complete answer")
        try:
            event = json.loads(data)
            if not isinstance(event, dict) or "error" in event:
                raise Blocked("engine reported a stream error")
            if event.get("choices") == [] and "usage" in event:
                continue
            choice, = event["choices"]
            delta = choice.get("delta", {})
            if (stopped or choice.get("index", 0) != 0 or not isinstance(delta, dict)
                    or delta.get("role", "assistant") != "assistant"
                    or delta.get("tool_calls") or delta.get("function_call") or delta.get("refusal")):
                raise Blocked("unexpected completion delta")
            text = delta.get("content")
            if text is not None:
                if not isinstance(text, str):
                    raise Blocked("unexpected content type")
                if text:
                    visible.append(text)
            finish = choice.get("finish_reason")
            if finish is not None:
                if finish != "stop":
                    raise Blocked("incomplete generation")
                stopped = True
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            raise Blocked("malformed completion event") from exc
    raise Blocked("interrupted generation")
