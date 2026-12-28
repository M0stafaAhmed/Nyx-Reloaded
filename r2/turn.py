"""Backend preparation only. No transcripts, inference or tool execution."""
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from uuid import uuid4
import json
import math
import re


class Blocked(Exception):
    pass


def digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Method:
    id: str
    domain: str
    subdomain: str
    document: str  # exact scoring document used by the decision checkpoint
    path: str
    sha256: str


@dataclass(frozen=True)
class Decision:
    catalog_sha256: str
    ids: tuple[str, ...]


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
            raise Blocked(f"context short by {deficit} tokens")
        return payload


def begin(conversation, prompt, attachments, methods, root, select):
    methods, attachments = tuple(methods), tuple(attachments)
    if not isinstance(prompt, str) or not conversation or any(type(a) is not bytes for a in attachments):
        raise Blocked("invalid input")
    by_id = {m.id: m for m in methods}
    if not methods or len(by_id) != len(methods) or any(
            not all(isinstance(v, str) and v.strip() for v in vars(m).values()) for m in methods):
        raise Blocked("invalid catalog")
    identity = catalog_hash(methods)
    try:
        decision = select(prompt, methods, identity)
    except Blocked:
        raise
    except Exception as exc:
        raise Blocked("routing unavailable") from exc
    if not isinstance(decision, Decision) or decision.catalog_sha256 != identity:
        raise Blocked("unavailable decision or stale catalog")
    ids = decision.ids
    if (type(ids) is not tuple or any(type(i) is not str or i not in by_id for i in ids)
            or len(ids) != len(set(ids))):
        raise Blocked("unknown or duplicate selection")
    selected = tuple(by_id[i] for i in ids)
    if len({m.sha256 for m in selected}) != len(selected):
        raise Blocked("duplicate method content")
    files = tuple(read_method(Path(root).resolve(), m) for m in selected)
    return Turn(conversation, prompt, attachments, decision, selected, files)


def verify_checkpoint(folder, config, identity):
    """Shared by the isolated profile check and live inference."""
    if not isinstance(config, dict):
        raise Blocked("invalid routing policy")
    threshold = config.get("threshold")
    if (config.get("catalog_sha256") != identity or config.get("score") != "raw_logit"
            or type(threshold) not in (int, float) or not math.isfinite(threshold)):
        raise Blocked("unverified catalog or scoring policy")
    if any(type(config.get(k)) is not int or config[k] < 1 for k in ("max_methods", "max_domains")):
        raise Blocked("missing selection limits")
    # Require a single pinned weights file and tokenizer/config inventory.
    inventory = config.get("files")
    if not isinstance(inventory, dict) or not {"model.safetensors", "config.json",
                                                "tokenizer_config.json"} <= inventory.keys():
        raise Blocked("incomplete checkpoint manifest")
    actual = {p.name for p in folder.iterdir() if p.name != "routing.json" and p.is_file()}
    if actual != set(inventory) or any(n.endswith(".index.json") or (folder / n).is_symlink() for n in actual):
        raise Blocked("checkpoint inventory mismatch")
    for name in actual:
        h = sha256()
        with (folder / name).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1048576), b""):
                h.update(chunk)
        if h.hexdigest() != inventory[name]:
            raise Blocked("checkpoint file changed")
    return threshold


def checkpoint_selector(directory, policy=None):
    """Local, CPU-only adapter for a trusted checkpoint with explicit routing metadata."""
    folder = Path(directory)

    def select(prompt, methods, identity):
        config = policy if policy is not None else json.loads((folder / "routing.json").read_text(encoding="utf-8"))
        threshold = verify_checkpoint(folder, config, identity)
        import torch
        from transformers import AutoTokenizer, AutoModelForSequenceClassification
        options = dict(local_files_only=True, trust_remote_code=False)
        tokenizer = AutoTokenizer.from_pretrained(str(folder), fix_mistral_regex=True, **options)
        model = AutoModelForSequenceClassification.from_pretrained(
            str(folder), use_safetensors=True, **options).to("cpu").eval()
        ranked = []
        with torch.inference_mode():
            for method in methods:
                pair = tokenizer(prompt, method.document, truncation=False, return_tensors="pt")
                if pair["input_ids"].shape[-1] > 320:
                    raise Blocked(f"untested pair length: {method.id}")
                score = model(**pair).logits.item()
                if not math.isfinite(score):
                    raise Blocked("invalid score")
                if score >= threshold:
                    ranked.append((-score, method.id))
        return limited_decision(methods, identity, ranked, config)
    return select

def limited_decision(methods, identity, ranked, config):
    domains = {m.id: m.domain for m in methods}
    selected, seen = [], set()
    for _, key in sorted(ranked):
        domain = domains[key]
        if domain not in seen and len(seen) >= config["max_domains"]:
            continue
        selected.append(key)
        seen.add(domain)
        if len(selected) == config["max_methods"]:
            break
    return Decision(identity, tuple(selected))
