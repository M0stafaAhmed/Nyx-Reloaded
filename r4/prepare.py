"""R4 draft import. One file, one session, no training authorization."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import unicodedata
import re

PARTS = ("train", "validation", "calibration", "regression",
         "new_holdout", "expanded_holdout", "related_holdout")
FIELDS = set("prompt decision methods context family why missing uncovered requirements optional irrelevant redundant_when".split())


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    check(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def string(s):
    return isinstance(s, str) and bool(s.strip())


def strings(seq):
    return (isinstance(seq, list) and all(map(string, seq))
            and len(set(seq)) == len(seq))


def registry(data):
    entries = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    check(isinstance(entries, dict) and isinstance(entries.get("subdomains"), list),
          "expected catalog/subdomains.json")
    ids = [e.get("id") if isinstance(e, dict) else None for e in entries["subdomains"]]
    check(ids and strings(ids), "empty or duplicate catalog IDs")
    return set(ids)


def normalize(row, catalog):
    check(isinstance(row, dict) and row.keys() <= FIELDS, "unknown field or non-object")
    for k in ("prompt", "decision", "family", "why", "missing"):
        if k in row or k in ("prompt", "decision"):
            check(string(row.get(k)), f"invalid {k}")
    status = row["decision"]
    check(status in ("direct", "selected", "uncertain", "incomplete"), "invalid decision")
    context = row.get("context", [])
    check(isinstance(context, list) and all(
        isinstance(c, dict) and set(c) == {"role", "text"}
        and c["role"] in ("assistant", "user") and string(c["text"])
        for c in context), "invalid context")
    check(("missing" in row) == (status == "uncertain"), "missing detail mismatch")
    gaps = row.get("uncovered", [])
    check(strings(gaps) and (bool(gaps) == (status == "incomplete")), "invalid uncovered")
    check(not ("requirements" in row and "methods" in row), "mixed label formats")

    def ids(items):
        check(strings(items) and set(items) <= catalog, "unknown or duplicate method ID")
        return sorted(items)

    methods = ids(row.get("methods", []))
    reqs = row.get("requirements", [
        {"id": m, "alternatives": [[m]]} for m in methods])
    check(isinstance(reqs, list), "invalid requirements")
    check((status != "selected" or reqs) and
          (status in ("selected", "incomplete") or not reqs), "decision/coverage mismatch")
    required, names, clean = set(), set(gaps), []
    for req in reqs:
        check(isinstance(req, dict) and set(req) == {"id", "alternatives"}
              and string(req["id"]) and req["id"] not in names, "invalid requirement")
        names.add(req["id"])
        alts = req["alternatives"]
        check(isinstance(alts, list) and alts, "empty alternatives")
        sets = sorted(ids(a) for a in alts)
        check(all(sets) and len(set(map(tuple, sets))) == len(sets), "invalid alternative")
        required.update(m for a in sets for m in a)
        clean.append({"id": req["id"], "alternatives": sets})
    optional, negative = ids(row.get("optional", [])), ids(row.get("irrelevant", []))
    check(not (required & set(optional) or (required | set(optional)) & set(negative)),
          "conflicting method roles")
    redundant = row.get("redundant_when", [])
    check(isinstance(redundant, list), "invalid redundancy")
    for rule in redundant:
        check(isinstance(rule, dict) and set(rule) == {"id", "after"}
              and ids([rule["id"]]) and ids(rule["after"])
              and rule["id"] not in rule["after"], "invalid redundancy rule")
    clean.extend({"id": g, "alternatives": []} for g in sorted(gaps))
    target = dict(status=status, requirements=clean, optional=optional,
                  irrelevant=negative, redundant_when=redundant, uncovered=sorted(gaps))
    if status == "uncertain":
        target["missing"] = row["missing"]
    return dict(prompt=row["prompt"], context=context, target=target,
                rationale=row.get("why"), review="draft")


def actions(target, prefix=()):
    """Derive positive actions lazily. Unjudged candidates are not negatives."""
    selected = set(prefix)
    check(len(prefix) == len(selected), "duplicate prefix")
    if target["status"] in ("direct", "uncertain"):
        check(not prefix, "unexpected prefix")
        return {"DIRECT" if target["status"] == "direct" else "ASK"}
    choices = set()
    for req in target["requirements"]:
        sets = req["alternatives"]
        if not any(set(a) <= selected for a in sets):
            choices.update(m for a in sets for m in a if m not in selected)
    def complete(picks):
        return all(any(set(a) <= picks for a in r["alternatives"])
                   for r in target["requirements"] if r["alternatives"])

    if choices:
        choices = {m for m in choices if not complete(selected | {m}) or
                   not any(complete((selected | {m}) - {old}) for old in selected)}
        check(choices, "redundant prefix requires review")
    if choices:
        blocked = {r["id"] for r in target["redundant_when"] if set(r["after"]) <= selected}
        check(not choices & blocked, "contradictory supervision requires review")
        return choices
    return {"NO_MATCH" if target["uncovered"] else "STOP"}


def pattern(text):
    normalized=" ".join(unicodedata.normalize("NFKC",text).casefold().split())
    # Conservative sibling guard. Pure numerical inputs can be distinct tasks.
    if any(c.isalpha() for c in normalized):
        return re.sub(r"(?<!\w)\d+(?:[.,]\d+)?(?!\w)", "<number>", normalized)
    return normalized


def preview(source, catalog_bytes, seed):
    catalog = registry(catalog_bytes)
    rows, seen, groups = [], {}, defaultdict(list)
    lines = source.decode("utf-8").split("\n")
    for line, raw in enumerate(lines, 1):
        if not raw and line > 1 and line == len(lines):
            break
        try:
            row = json.loads(raw, object_pairs_hook=unique)
            record = normalize(row, catalog)
            canonical(record)
            key = digest(canonical([record["context"], record["prompt"]]))
            check(key not in seen, f"duplicate or conflicting input with line {seen.get(key)}")
            seen[key] = line
            # Conservative grouping for identical prompts with different histories.
            family = row.get("family")
            prompt = pattern(record["prompt"])
            groups["prompt:" + prompt].append(key)
            if family:
                groups["family:" + " ".join(unicodedata.normalize("NFKC", family).casefold().split())].append(key)
            rows.append(dict(record, id=key, line=line))
        except ValueError as exc:
            raise ValueError(f"line {line}: {exc}") from exc
    check(rows, "empty dataset")
    parent = {k: k for k in seen}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for members in groups.values():
        for k in members[1:]:
            a, b = root(members[0]), root(k)
            parent[max(a, b)] = min(a, b)
    ordered = sorted({root(k) for k in seen}, key=lambda k: digest(canonical([seed, k])))
    # Preview only. Reserve one family per evaluation partition when possible.
    n = min(len(ordered) // len(PARTS), max(1, len(ordered) // 20))
    mapping = {k: PARTS[1 + i % (len(PARTS) - 1)] if i < (len(PARTS) - 1)*n else "train"
               for i, k in enumerate(ordered)}
    for row in rows:
        group = root(row["id"])
        row.update(group_id=group, proposed_partition=mapping[group])
    counts = Counter(mapping.values())
    return dict(schema="nyx.preview/1", source_sha256=digest(source),
                registry_sha256=digest(catalog_bytes), split_seed=seed,
                groups={p: counts[p] for p in PARTS}, rows=rows,
                approved_rows=0, promotable=False, comparison="Can't compare yet")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--seed", required=True, type=int)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    try:
        report = preview(args.dataset.read_bytes(), args.catalog.read_bytes(), args.seed)
        payload = canonical(report) + b"\n"
        with args.output.open("xb") as out:
            out.write(payload)
        print(f"{len(report['rows'])} draft cases. Can't compare yet. No training or activation.")
    except (OSError, ValueError) as error:
        parser.error(str(error))
