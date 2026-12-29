"""Studio-only owner routes. No listener, external paths or model management API."""
from ipaddress import ip_address
from fastapi import Depends, HTTPException, Request
from fastapi.responses import JSONResponse


def mount(app, jobs, authenticate):
    prefix = "/api/nyx/r4/"
    class Gate:
        def __init__(self,app):
            self.app = app

        async def __call__(self,scope,receive,send):
            path = scope.get("path","")
            if (scope["type"]!="http" or path.startswith((prefix,"/api/auth/"))
                or scope["method"] in ("GET","HEAD","OPTIONS")):
                return await self.app(scope,receive,send)
            with jobs.lock:
                busy = jobs.busy()
                if not busy:
                    jobs.inflight += 1
            if busy:
                return await JSONResponse({"detail":"NYX training slot held"},409)(scope,receive,send)
            try:
                await self.app(scope,receive,send)
            finally:
                with jobs.lock:
                    jobs.inflight -= 1
    app.add_middleware(Gate)

    @app.post(prefix+"{op}",include_in_schema=False)
    def handle(op:str, request:Request, body:dict, subject=Depends(authenticate)):
        try:
            local = request.client and ip_address(request.client.host).is_loopback
        except ValueError:
            local = False
        if (not local or subject != jobs.owner or request.headers.get("x-nyx-studio")!="1"
                or request.headers.get("sec-fetch-site","same-origin")!="same-origin"):
            raise HTTPException(403,"owner loopback required")
        try:
            if op=="history":
                return jobs.history()
            if op=="preview":
                draft,sha = jobs.review(body)
                return dict(groups=draft["groups"],sha=sha,rows=len(draft["rows"]))
            if op=="save":
                return jobs.save(body)
            if op=="load":
                return jobs.load(body["name"])
            if op=="start":
                return dict(id=jobs.start(body))
            if op=="cancel":
                return dict(id=jobs.cancel(body["id"]))
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        except (AttributeError,KeyError,TypeError,OverflowError) as exc:
            raise HTTPException(422,"invalid job input") from exc
        raise HTTPException(404,"unknown action")


def install(app, owner, home, active):
    if not owner or not home:
        return
    from auth.authentication import get_current_subject
    from .jobs import Jobs
    mount(app,Jobs(home,owner,active),get_current_subject)
