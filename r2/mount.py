"""Optional mount for an isolated Studio backend. No listener or side effects at import."""
from ipaddress import ip_address
from uuid import uuid4
import re
from threading import Lock

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .decision import Blocked, Halt


def install(app, *, owner=None, factory=None):
    from auth.authentication import get_current_subject

    def unbound(conversation, body):
        raise Halt("unavailable", "unbound")

    mount(app, get_current_subject, owner, factory or unbound, disabled=owner is None)


def mount(app, authenticate, owner, factory, *, disabled=False):
    if not disabled and (not isinstance(owner, str) or not owner.strip()):
        raise ValueError("Studio owner subject required")
    slot = Lock()
    admitted = {}  # Bounded per-process replay guard. No prompt or reply stored.

    @app.post("/api/nyx/r2/chat/completions", include_in_schema=False)
    def complete(request: Request, body: dict, subject=Depends(authenticate)):
        try:
            local = request.client and ip_address(request.client.host).is_loopback
        except ValueError:
            local = False
        if not local or not subject or (not disabled and subject != owner):
            raise HTTPException(403, "Owner loopback only")
        if disabled:
            raise HTTPException(503, "unavailable: unbound", headers={"X-NYX-Decision": "unavailable"})
        if not slot.acquire(blocking=False):
            raise HTTPException(409, "Another turn is active")
        try:
            if set(body) != {"conversation", "request", "request_id"} or not isinstance(body["request"], dict):
                raise HTTPException(422, "Expected conversation and request")
            conversation = body["conversation"]
            if not isinstance(conversation, str) or not conversation.strip():
                raise HTTPException(422, "Invalid conversation")
            key = body["request_id"]
            if type(key) is not str or not re.fullmatch("[0-9a-f]{32}", key):
                raise HTTPException(422, "Invalid request identity")
            if key in admitted:
                raise HTTPException(409, "Turn already admitted")
            if len(admitted) >= 4096:
                del admitted[next(iter(admitted))]
            admitted[key] = None
            session = factory(conversation, body["request"])
            message = session.complete()
            headers = {"Cache-Control": "no-store"}
            status = getattr(getattr(getattr(session, "turn", None), "decision", None), "status", None)
            if status in ("direct", "selected"):
                headers["X-NYX-Decision"] = status
            return JSONResponse({"id": "chatcmpl-" + uuid4().hex,
                                 "object": "chat.completion", "model": "Prometheus",
                                 "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]},
                                headers=headers)
        except Halt as exc:
            raise HTTPException(503 if exc.status == "unavailable" else 422, str(exc),
                                headers={"X-NYX-Decision": exc.status, "Cache-Control": "no-store"}) from None
        except Blocked as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            slot.release()
