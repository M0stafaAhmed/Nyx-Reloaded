"""Backend preparation only. No transcripts, inference or tool execution."""
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json
from .decision import Blocked, Decision, Halt, resolve
import re


class ContextOverflow(Blocked):
    """The verified render exceeded the available context."""


def digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Method:
    id: str
    domain: str
    subdomain: str
    title: str
    path: str
    sha256: str
    scope: str = "unspecified"
    token_cost: int = 0


def catalog_hash(methods):
    return digest(json.dumps([vars(m) for m in methods], ensure_ascii=False,
                             sort_keys=True, separators=(",", ":")).encode())


def read_method(root, method):
    try:
        relative = Path(method.path)
        if (relative.anchor or ".." in relative.parts or ":" in method.path
                or "\\" in method.path):
            raise Blocked(f"invalid path for {method.id}")
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise Blocked(f"outside method root: {method.id}")
        raw = path.read_bytes()
        if digest(raw) != method.sha256:
            raise Blocked(f"changed method: {method.id}")
        text = raw.decode("utf-8")
        if not text.strip() or re.search(r"</?think\s*>", text, re.I):
            raise Blocked(f"empty file or conflicting delimiter: {method.id}")
        return text
    except (OSError, UnicodeError, RuntimeError, ValueError) as exc:
        raise Blocked(f"unreadable method: {method.id}") from exc


@dataclass(frozen=True)
class Turn:
    conversation: str
    prompt: str = field(repr=False)
    attachments: tuple[bytes, ...] = field(repr=False)
    decision: Decision
    selected: tuple[Method, ...] = field(repr=False)
    files: tuple[str, ...] = field(repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)

    def prepare(self, events, render_and_count, *, context, generation, tools):
        """Rebuild from the immutable turn plus this turn's completed tool exchanges."""
        if any(type(n) is not int or n < 0 for n in (context, generation, tools)) or not generation:
            raise Blocked("invalid token reserves")
        payload = dict(turn_id=self.id, conversation=self.conversation, user=self.prompt,
                       attachments=self.attachments, methods=self.files, events=tuple(events))
        count = render_and_count(**payload)
        if type(count) is not int or count < 1:
            raise Blocked("rendered token count unavailable")
        deficit = count + generation + tools - context
        if deficit > 0:
            raise ContextOverflow(f"context short by {deficit} tokens")
        return payload


def begin(conversation, prompt, attachments, methods, root, select, *, history=(), input_budget=0):
    methods, attachments = tuple(methods), tuple(attachments)
    if not isinstance(prompt, str) or not conversation or any(type(a) is not bytes for a in attachments):
        raise Blocked("invalid input")
    if select is None:
        raise Halt("unavailable", "unbound")
    if not methods or any(
            not isinstance(m, Method) or not isinstance(m.sha256, str) or
            type(m.token_cost) is not int or m.token_cost < 0 or
            not re.fullmatch("[a-f0-9]{64}", m.sha256) or
            not all(isinstance(v, str) and v.strip() for k,v in vars(m).items() if k != "token_cost") for m in methods):
        raise Blocked("invalid catalog")
    by_id = {m.id: m for m in methods}
    if len(by_id) != len(methods) or len({m.path.casefold() for m in methods}) != len(methods):
        raise Blocked("duplicate catalog entry")
    identity = catalog_hash(methods)
    turn_id = uuid4().hex
    decision = resolve(select, turn_id=turn_id, prompt=prompt, methods=methods,
                       history=tuple(history), attachments=attachments,
                       catalog_sha256=identity, input_budget=input_budget)
    ids = decision.ids
    selected = tuple(by_id[i] for i in ids)
    if len({m.sha256 for m in selected}) != len(selected):
        raise Blocked("duplicate method content")
    files = tuple(read_method(Path(root).resolve(), m) for m in selected)
    return Turn(conversation, prompt, attachments, decision, selected, files, turn_id)
