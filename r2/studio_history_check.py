"""Run with python -m r2.studio_history_check PATH_TO_ISOLATED_STUDIO_BACKEND."""
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types

PIN = "7a9bf28a694431c3235e252382dbd0959e2a3bf451f7b3dfe763b189a5c5db95"


def worker():
    backend = Path(sys.argv[2]).resolve(strict=True)
    home = Path.cwd().resolve()
    if not (home / ".nyx-test").is_file():
        raise RuntimeError("isolated test directory required")
    db_file = backend / "storage/studio_db.py"
    if hashlib.sha256(db_file.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != PIN:
        raise RuntimeError("unexpected Studio database source")
    sys.path.insert(0, str(backend))
    # Only replace logging. Use Studio's schema, transactions, conflict guards and row reader.
    for module in ("loggers", "structlog"):
        sys.modules[module] = types.SimpleNamespace(get_logger=logging.getLogger)
    from storage import studio_db as db
    if Path(db.__file__).resolve() != db_file.resolve() or not db.studio_db_path().resolve().is_relative_to(home):
        raise RuntimeError("refusing non-test database")
    action = sys.argv[3]
    if action == "write":
        messages = json.load(sys.stdin)
        db.upsert_chat_thread(dict(id="c",createdAt=1,modelType="local",modelId="Prometheus"))
        db.sync_chat_messages("c", messages)
        db.sync_chat_messages("c", messages)
    elif action == "rollback":
        import sqlite3
        conn = db.get_connection()
        try:
            conn.execute("""CREATE TRIGGER nyx_fail_second BEFORE INSERT ON chat_messages
                WHEN NEW.id='6' BEGIN SELECT RAISE(ABORT,'fixture interruption'); END""")
            conn.commit()
        finally:
            conn.close()
        logging.disable(logging.ERROR)  # Expected failure injection.
        try:
            db.sync_chat_messages("c", json.load(sys.stdin))
        except sqlite3.IntegrityError as exc:
            if "fixture interruption" not in str(exc):
                raise
        else:
            raise AssertionError("failure injection did not execute")
    elif action != "read":
        raise ValueError(action)
    print(json.dumps(db.list_chat_messages("c")))


def run(backend):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from r2.mount import mount
    from r2.studio import StudioTurn
    from r2.turn import Decision, Method, digest
    from r2.test_composer import Composer
    case = Composer()
    backend = Path(backend).resolve(strict=True)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / ".nyx-test").touch()
        env = {k:v for k,v in os.environ.items() if k in (
            "PATH","SystemRoot","SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","LANG")}
        for key in ("HOME","USERPROFILE","TMP","TEMP","TMPDIR","APPDATA","LOCALAPPDATA"):
            env[key] = tmp
        env.update(UNSLOTH_HOME=str(root/"unsloth"), UNSLOTH_STUDIO_HOME=str(root/"unsloth/studio"))

        def db(action, messages=None):
            args = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--worker",
                    str(backend), action]
            return json.loads(subprocess.check_output(args, cwd=tmp, env=env,
                              input=json.dumps(messages).encode(), timeout=30))

        marker = "NYX_SYNTHETIC_PRIVATE_901"
        (root/"fixture.md").write_bytes(marker.encode())
        method = Method("A","D","S","doc","fixture.md",digest(marker.encode()))
        calls, sent = [], []
        def select(text, methods, identity):
            calls.append(text)
            return Decision(identity, ("A",) if len(calls)==1 else ())
        def engine(route, body):
            if route == "/apply-template":
                msgs = body["messages"]
                return {"prompt":"".join(m["content"] for m in msgs)+"<think>"+msgs[-1].get("reasoning_content","")}
            if route == "/tokenize":
                return {"tokens":[1,2,3]}
            case.assertEqual(route, "/v1/chat/completions")
            sent.append(body)
            return {"choices":[{"finish_reason":"stop","message":{
                "role":"assistant","content":"OK","reasoning_content":"HIDDEN_DELTA_17"}}]}
        app = FastAPI()
        mount(app,lambda:"owner","owner",lambda cid,body: StudioTurn(
            cid,body,[method],select,root,engine,128,8))
        history = []
        def add(role, text):
            history.append(dict(id=str(len(history)+1),threadId="c",role=role,
                parentId=history[-1]["id"] if history else None,createdAt=len(history)+2,
                content=[{"type":"text","text":text}]))
        prompts = ["  راجع الملف\n","تابع"]
        with TestClient(app, client=("127.0.0.1",8123)) as client:
            for i, prompt in enumerate(prompts):
                add("user",prompt)
                if not i:
                    history[-1]["attachments"]=[dict(id="doc",type="document",name="source.md",
                        contentType="text/markdown",status={"type":"complete"},
                        content=[{"type":"text","text":"بيانات الملف"}])]
                payload = case.js("""
                  import {capture,compose} from './nyx-turn.ts';
                  const parts = m => [...m.content,...(m.attachments??[]).flatMap(a=>a.content)].map(p=>p.text);
                  const messages=input.map(m=>({role:m.role,content:parts(m).join("\\n")}));
                  console.log(compose({messages,model:"Prometheus",max_tokens:32},"c",capture(input,parts,t=>t)));
                """,history)
                reply=client.post("/api/nyx/r2/chat/completions",json=payload)
                case.assertEqual(reply.status_code,200)
                text=case.js("""
                  import {nyxReply} from './nyx-turn.ts';
                  const chunks=await Array.fromAsync(nyxReply(async()=>Response.json(input),"{}",
                    new AbortController().signal,()=>true));
                  console.log(JSON.stringify(chunks[0].choices[0].delta.content));
                """,reply.json())
                add("assistant",text)
                case.assertEqual(db("write",history),history)
                restored=db("read")
                case.assertEqual(restored,history)
                history=restored
        case.assertEqual(calls,prompts)
        case.assertEqual(len(sent),2)
        case.assertIn(marker,json.dumps(sent[0]))
        case.assertNotIn(marker,json.dumps(sent[1]))
        case.assertEqual(json.dumps(sent[1],ensure_ascii=False).count("بيانات الملف"),1)
        for forbidden in (marker,"HIDDEN_DELTA_17","reasoning_content","<attached_files>"):
            case.assertNotIn(forbidden,json.dumps(history))
        before = history.copy()
        add("user","uncommitted")
        add("assistant","uncommitted")
        case.assertEqual(db("rollback", history),before)
        case.assertEqual(db("read"),before)
        print("PASS: Studio SQLite, rollback, 2 fresh-process reopens, 4 rows, 1 attachment, duplicate saves, 2 selections")


if __name__ == "__main__":
    if sys.argv[1:] and sys.argv[1]=="--worker":
        worker()
    else:
        run(sys.argv[1])
