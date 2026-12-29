"""Immutable local records and isolated shadow pointer. Never activates Studio."""
import json
import sqlite3
from contextlib import contextmanager
from prepare import canonical, check, digest, string


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.commit()
    except BaseException:
        db.rollback()
        raise


def connect(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=15)
    db.execute("PRAGMA synchronous=FULL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS versions(
        kind TEXT, name TEXT, rev INTEGER, sha TEXT, body BLOB,
        PRIMARY KEY(kind,name,rev));
    CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, state TEXT, detail BLOB, start REAL, owner TEXT);
    CREATE TABLE IF NOT EXISTS shadow(
        seq INTEGER PRIMARY KEY, target TEXT, reviewer TEXT, previous TEXT);
    """)
    return db


def latest(db, kind, name, revision=None):
    query = "SELECT rev,sha,body FROM versions WHERE kind=? AND name=?"
    params = [kind,name]
    if revision is not None:
        query += " AND rev=?"
        params.append(revision)
    result = db.execute(query+" ORDER BY rev DESC LIMIT 1",params).fetchone()
    if not result:
        return None
    rev, sha, body = result
    check(isinstance(body,bytes) and digest(body)==sha,"record digest mismatch")
    return dict(rev=rev,sha=sha,value=json.loads(body))


def write(db, kind, name, value, expected):
    check(db.in_transaction and string(name),"missing transaction or name")
    old = latest(db,kind,name)
    check((old["rev"] if old else 0)==expected,"stale draft, reload or save a copy")
    body = canonical(value)
    db.execute("INSERT INTO versions VALUES(?,?,?,?,?)",
               (kind,name,expected+1,digest(body),body))
    return latest(db,kind,name)


def continuity(db, records, reviewer):
    """Only explicitly approved portable knowledge and conversation copies."""
    check(string(reviewer) and records,"empty import")
    received = {}
    with transaction(db):
        for r in records:
            check(set(r)=={"kind","id","text","sha","approved"} and
                  r["kind"] in ("knowledge","conversation") and string(r["text"])
                  and r["approved"] is True and digest(r["text"].encode())==r["sha"],
                  "unapproved or changed continuity item")
            k = (r["kind"],r["id"])
            check(k not in received,"duplicate item")
            received[k] = write(db,*k,dict(r,reviewer=reviewer),0)["sha"]
    return received


def pointer(db):
    row = db.execute("SELECT seq,target FROM shadow ORDER BY seq DESC LIMIT 1").fetchone()
    return row or (0,None)


def switch(db, expected, target, reviewer, verify):
    """Compare-and-swap, also used for rollback. Null target disables routing."""
    check(string(reviewer),"reviewer required")
    with transaction(db):
        version, prior = pointer(db)
        check(version==expected,"stale pointer")
        if target is not None:
            check(string(target) and verify(target) is True,"unapproved shadow target")
        db.execute("INSERT INTO shadow(target,reviewer,previous) VALUES(?,?,?)",
                   (target,reviewer,prior))
    return pointer(db)
