"""nyx.decision/1. The host owns turn identity and trusted provider binding."""
import json
import re
from dataclasses import dataclass, field


class Blocked(Exception):
    pass


class Halt(Blocked):
    def __init__(self, status, reason, uncovered=()):
        self.status, self.reason, self.uncovered = status, reason, uncovered
        super().__init__(f"{status}: {reason}")


@dataclass(frozen=True)
class Request:
    turn_id: str
    prompt: str = field(repr=False)
    history: tuple = field(repr=False)
    attachments: tuple = field(repr=False)
    methods: tuple = field(repr=False)
    catalog_sha256: str
    bundle_sha256: str
    input_budget: int


@dataclass(frozen=True)
class Decision:
    status: str
    ids: tuple[str, ...]
    catalog_sha256: str
    bundle_sha256: str
    stop_reason: str
    steps: int


REASONS = {
    "direct": {"no_specialist_needed"},
    "selected": {"sufficient"},
    "uncertain": {"ambiguous", "low_confidence"},
    "incomplete": {"no_match", "budget_exhausted", "no_progress"},
    "unavailable": {"unbound", "invalid_bundle", "timeout", "integrity_error", "service_error"},
}
FIELDS = set("schema turn_id bundle_sha256 catalog_sha256 status method_ids stop_reason uncovered steps".split())


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def validate(raw, request):
    def require(condition):
        if not condition:
            raise ValueError("invalid decision")

    require(type(raw) is str)
    data = json.loads(raw, object_pairs_hook=unique)
    require(type(data) is dict and data.keys() == FIELDS)
    require(data["schema"] == "nyx.decision/1" and data["turn_id"] == request.turn_id)
    status, reason = data["status"], data["stop_reason"]
    require(type(status) is str and type(reason) is str and reason in REASONS.get(status, ()))
    for key in ("catalog_sha256", "bundle_sha256"):
        require(data[key] == getattr(request, key) or
                (status == "unavailable" and reason == "unbound" and data[key] is None))
    ids, gaps, steps = data["method_ids"], data["uncovered"], data["steps"]
    require(type(steps) is int and steps >= 0)
    for values in (ids, gaps):
        require(type(values) is list and all(type(v) is str and v.strip() for v in values))
        require(len(set(values)) == len(values))
    require(set(ids) <= {m.id for m in request.methods})
    require((not ids or status in ("selected", "incomplete")) and (ids or status != "selected"))
    require((not gaps or status in ("uncertain", "incomplete")) and (gaps or status != "incomplete"))
    if status not in ("direct", "selected"):
        raise Halt(status, reason, tuple(gaps))
    return Decision(status, tuple(ids), request.catalog_sha256, request.bundle_sha256, reason, steps)


def resolve(provider, **fields):
    if provider is None:
        raise Halt("unavailable", "unbound")
    bundle = getattr(provider, "bundle_sha256", None)
    if type(bundle) is not str or not re.fullmatch("[0-9a-f]{64}", bundle):
        raise Halt("unavailable", "invalid_bundle")
    request = Request(bundle_sha256=bundle, **fields)
    try:
        raw = provider(request)
    except TimeoutError:
        raise Halt("unavailable", "timeout") from None
    except Exception:
        raise Halt("unavailable", "service_error") from None
    try:
        return validate(raw, request)
    except (ValueError, TypeError, RecursionError):
        raise Halt("unavailable", "integrity_error") from None
