"""Local owner controls for the installed NYX web application."""
from functools import lru_cache
import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from auth.authentication import get_current_subject
from auth.policy import require_owner
from standalone.nyx_changelog import changelog
from standalone.update_channel import Channel, UpdateError
from utils.account_context import current_account
from utils.client_ip import is_direct_local_request

log = logging.getLogger(__name__)


async def check_session(request: Request):
    if not is_direct_local_request(request) or not current_account().is_signed_in_owner:
        raise HTTPException(403, "Open NYX on the installation computer and sign in as owner.")
    if request.method == "POST":
        origin = request.headers.get("origin")
        if not origin or origin != f"{request.url.scheme}://{request.headers['host']}":
            raise HTTPException(403, "Use the local NYX window to schedule updates.")


router = APIRouter(prefix="/api/nyx/updates", dependencies=[
    Depends(get_current_subject), Depends(require_owner), Depends(check_session),
])


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current: str = Field(pattern="^[0-9a-f]{40}$")
    target: str = Field(pattern="^[0-9a-f]{40}$")


@lru_cache(maxsize=1)
def installed_channel():
    return Channel()


def respond(action=None, selected=None, refresh=False):
    try:
        channel = installed_channel()
        if action == "cancel":
            channel.cancel(selected.current, selected.target)
        elif action:
            channel.queue(selected.current, selected.target, rollback=action == "rollback")
        return channel.status(refresh=refresh)
    except UpdateError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, ValueError, KeyError) as exc:
        log.exception("Cannot access NYX update state")
        raise HTTPException(500, "Check NYX update files and available disk space.") from exc


@router.get("")
def status(refresh: bool = False):
    return respond(refresh=refresh)


@router.get("/changelog")
def release_notes(current: str = Query(pattern="^[0-9a-f]{40}$"),
                  target: str = Query(pattern="^[0-9a-f]{40}$")):
    try:
        return dict(current=current, target=target,
                    releases=changelog(installed_channel(), current, target))
    except UpdateError as exc:
        raise HTTPException(409, str(exc)) from exc
    except (OSError, ValueError, KeyError) as exc:
        log.exception("Cannot read NYX release notes")
        raise HTTPException(500, "Could not read the NYX release notes.") from exc


@router.post("/{action}")
def change(action: Literal["queue", "rollback", "cancel"], selected: Selection):
    return respond(action, selected)
