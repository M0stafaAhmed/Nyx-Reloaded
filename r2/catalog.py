"""Join NYX training documents with a trusted, separate file inventory."""
import json
from pathlib import Path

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


def document(value):
    # NYX 16ec0bcf nyx_dataset.diagnostics.canonical_method
    if isinstance(value, (dict, list)):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    if not isinstance(value, str):
        raise Blocked("invalid training document")
    return value.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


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
            methods.append(Method(key, document=document(docs[key]), **row))
        hashes = {m.id: digest(m.document.encode()) for m in methods}
        if hashes != metrics["dataset"]["method_content_hashes"]:
            raise Blocked("checkpoint scoring documents differ")
        return tuple(methods)
    except (AttributeError, KeyError, TypeError, ValueError, OSError) as exc:
        raise Blocked("catalog or checkpoint evidence unavailable") from exc


def connect(scoring, inventory, checkpoint, policy):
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
        recorded = metrics["provenance"]["selection_policy"]
        for key in ("threshold", "max_methods", "max_domains"):
            if recorded[key] != "unknown" and recorded[key] != config[key]:
                raise Blocked("policy conflicts with checkpoint")
        return methods, checkpoint_selector(folder, config)
    except (KeyError, TypeError, OSError, ValueError) as exc:
        raise Blocked("routing configuration unavailable") from exc
