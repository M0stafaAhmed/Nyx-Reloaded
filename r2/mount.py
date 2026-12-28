"""Optional mount for an isolated Studio backend. No listener or side effects at import."""
from ipaddress import ip_address
from uuid import uuid4
from threading import Lock

from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse

from .studio import LocalEngine, StudioTurn
from .turn import Blocked


def install(app, *, scoring, inventory, checkpoint, policy, root, context, reserve,
            port=55547, owner, engine_stream=False):
    from auth.authentication import get_current_subject

    def factory(conversation, body):
        return StudioTurn.open(conversation, body, scoring=scoring, inventory=inventory,
                               checkpoint=checkpoint, policy=policy, root=root,
                               context=context, reserve=reserve, engine=LocalEngine(port, stream=engine_stream))
    mount(app, get_current_subject, owner, factory)


def mount(app, authenticate, owner, factory):
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("Studio owner subject required")
    slot = Lock()

    @app.post("/api/nyx/r2/chat/completions", include_in_schema=False)
    def complete(request: Request, body: dict, subject=Depends(authenticate)):
        try:
            local = request.client and ip_address(request.client.host).is_loopback
        except ValueError:
            local = False
        if not local or subject != owner:
            raise HTTPException(403, "Owner loopback only")
        if not slot.acquire(blocking=False):
            raise HTTPException(409, "Another turn is active")
        try:
            if set(body) != {"conversation", "request"} or not isinstance(body["request"], dict):
                raise HTTPException(422, "Expected conversation and request")
            conversation = body["conversation"]
            if not isinstance(conversation, str) or not conversation.strip():
                raise HTTPException(422, "Invalid conversation")
            session = factory(conversation, body["request"])
            message = session.complete()
            return JSONResponse({"id": "chatcmpl-" + uuid4().hex,
                                 "object": "chat.completion", "model": "Prometheus",
                                 "choices": [{"index": 0, "message": message, "finish_reason": "stop"}]},
                                headers={"Cache-Control": "no-store"})
        except Blocked as exc:
            raise HTTPException(422, str(exc)) from None
        finally:
            slot.release()
