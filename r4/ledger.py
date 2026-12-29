"""Private Studio-side review and split ledger. Never expose the DB as dataset input."""
from collections import Counter, defaultdict
import json
import unicodedata

from prepare import PARTS, canonical, check, digest, preview, string, pattern


def fingerprint(text):
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return digest(normalized.encode())


def freeze(db, source, catalog, seed, reviews, *, source_id, reviewer, expected_preview):
    """Commit one reviewed session atomically. Reviews come from the trusted UI."""
    check(string(source_id) and string(reviewer) and type(seed) is int, "invalid identity or seed")
    draft = preview(source, catalog, seed)
    check(digest(canonical(draft)) == expected_preview, "stale review")
    raw = [json.loads(line) for line in source.decode().split("\n") if line]
    check(set(reviews) == {r["id"] for r in draft["rows"]}, "incomplete review")
    groups = defaultdict(list)
    aliases = defaultdict(set)
    for record in draft["rows"]:
        key = record["id"]
        review = reviews[key]
        check(review.get("state") in ("approved", "disputed", "quarantined", "draft")
              and string(review.get("rationale")) and string(review.get("locale")),
              "missing review details")
        group = record["group_id"]
        groups[group].append(record)
        aliases[group].add("prompt:" + fingerprint(record["prompt"]))
        aliases[group].add("template:" + fingerprint(pattern(record["prompt"])))
        family = raw[record["line"] - 1].get("family")
        if family:
            aliases[group].add("family:" + fingerprint(family))
        record["review"] = dict(state=review["state"], reviewer_id=reviewer,
                                rationale=review["rationale"])
        record.pop("rationale")
        record.update(source_id=source_id, locale=review["locale"])
    session = digest(canonical([draft["source_sha256"], draft["registry_sha256"],
                                seed, reviewer, source_id, reviews]))
    check(not db.in_transaction, "transaction already open")
    db.execute("BEGIN IMMEDIATE")
    try:
        db.execute("CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, body BLOB, sha TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS history(alias TEXT, session TEXT, part TEXT,"
                   " PRIMARY KEY(alias,session))")
        prior = db.execute("SELECT body,sha FROM sessions WHERE id=?", (session,)).fetchone()
        if prior:
            check(digest(prior[0]) == prior[1], "corrupt session")
            db.commit()
            return json.loads(prior[0])
        decisions = {}
        for group, members in groups.items():
            prior_parts = {p for alias in aliases[group] for p, in db.execute(
                "SELECT part FROM history WHERE alias=?", (alias,))}
            part = members[0]["proposed_partition"]
            reason = None
            if any(r["review"]["state"] != "approved" for r in members):
                reason = "family review unresolved"
            elif prior_parts and (prior_parts != {"train"} or part != "train"):
                reason = "historical split or protected evaluation overlap"
            if reason:
                part = "quarantine"
            decisions[group] = part
            for r in members:
                r.pop("proposed_partition")
                r.update(partition=part, exclusion=reason)
        counts = Counter(decisions.values())
        parts = (*PARTS, "quarantine")
        report = dict(schema="nyx.review/1", session=session, split_seed=seed,
                      source_sha256=draft["source_sha256"], registry_sha256=draft["registry_sha256"],
                      rows=draft["rows"], groups={p: counts[p] for p in parts},
                      cases={p: dict(Counter(r["target"]["status"] for r in draft["rows"]
                                            if r["partition"] == p)) for p in parts},
                      missing_partitions=[p for p in PARTS if not counts[p]], promotable=False)
        body = canonical(report)
        db.execute("INSERT INTO sessions VALUES(?,?,?)", (session, body, digest(body)))
        db.executemany("INSERT INTO history VALUES(?,?,?)",
                       ((a, session, decisions[g]) for g in aliases for a in sorted(aliases[g])))
        db.commit()
        return report
    except BaseException:
        db.rollback()
        raise


def training_rows(db, session):
    item = db.execute("SELECT body,sha FROM sessions WHERE id=?", (session,)).fetchone()
    check(item and isinstance(item[0], bytes) and digest(item[0]) == item[1], "missing or corrupt review")
    report = json.loads(item[0])
    check(report["session"] == session, "session mismatch")
    rows = [r for r in report["rows"] if r["partition"] == "train"]
    check(rows and all(r["review"]["state"] == "approved" for r in rows),
          "no eligible training rows")
    return rows
