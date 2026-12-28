"""Join NYX training documents with a trusted, separate file inventory."""
import json
import math
from pathlib import Path

from .training_text import canonical_method, method_content_hashes
from .turn import Blocked, Method, catalog_hash, digest, checkpoint_selector


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Blocked("duplicate JSON key")
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)


def load_catalog(scoring, inventory, metrics):
    """Both input paths are operator configuration, never message fields."""
    try:
        raw = Path(scoring).read_bytes()
        docs = decode(raw)
        entries = decode(Path(inventory).read_bytes())
        if not isinstance(docs, dict) or not docs or not isinstance(entries, dict) or docs.keys() != entries.keys():
            raise Blocked("training and file catalogs disagree")
        raw_pin = metrics.get("data_hashes", {}).get("methods.json")
        if raw_pin is not None and digest(raw) != raw_pin:
            raise Blocked("methods.json drift")
        methods = []
        for key in sorted(docs):
            row = entries[key]
            if not isinstance(row, dict) or set(row) != {"domain", "subdomain", "path", "sha256"}:
                raise Blocked("invalid method inventory")
            if not isinstance(docs[key], (dict, list, str)):
                raise Blocked("invalid training document")
            methods.append(Method(key, document=canonical_method(docs[key]), **row))
        hashes = method_content_hashes(docs)
        if hashes != metrics["dataset"]["method_content_hashes"]:
            raise Blocked("checkpoint scoring documents differ")
        return tuple(methods)
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        raise Blocked("catalog or checkpoint evidence unavailable") from exc


def binding(scoring, inventory, checkpoint, policy):
    """Bind operator-reviewed policy to the original, read-only trainer export."""
    try:
        folder = Path(checkpoint)
        metrics_bytes = (folder / "metrics.json").read_bytes()
        metrics = decode(metrics_bytes)
        config = decode(Path(policy).read_bytes())
        if config["files"]["metrics.json"] != digest(metrics_bytes):
            raise Blocked("checkpoint metrics changed")
        methods = load_catalog(scoring, inventory, metrics)
        if catalog_hash(methods) != config["catalog_sha256"]:
            raise Blocked("stale file inventory")
        provenance = metrics.get("provenance", {})
        if not isinstance(provenance, dict):
            raise Blocked("invalid checkpoint provenance")
        recorded = provenance.get("selection_policy", {})
        if not isinstance(recorded, dict):
            raise Blocked("invalid recorded routing policy")
        policy_verified = True
        for key in ("threshold", "max_methods", "max_domains"):
            value = recorded.get(key, "unknown")
            if value == "unknown":
                policy_verified = False
                continue
            if key == "threshold":
                valid = type(value) in (int, float) and math.isfinite(value)
            else:
                valid = type(value) is int and value > 0
            if not valid:
                raise Blocked("invalid recorded routing policy")
            if key not in config:
                raise Blocked("missing scoring policy field: " + key)
            if value != config[key]:
                raise Blocked("policy conflicts with checkpoint")
        config["policy_verified"] = policy_verified
        return methods, config
    except (KeyError, TypeError, OSError, ValueError, OverflowError) as exc:
        raise Blocked("routing configuration unavailable") from exc

def connect(scoring, inventory, checkpoint, policy):
    methods, config = binding(scoring, inventory, checkpoint, policy)
    if not config["policy_verified"]:
        raise Blocked("unverified routing policy — missing or unknown selection_policy values")
    selector = checkpoint_selector(checkpoint, config)
    selector.policy_verified = config["policy_verified"]
    return methods, selector
