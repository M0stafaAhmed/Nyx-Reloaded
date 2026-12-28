import json
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from r2.catalog import connect, load_catalog
from r2.studio import LocalEngine, StudioTurn
from r2.turn import Blocked, Decision, digest, limited_decision, catalog_hash


class Bridge(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.docs = self.root / "methods.json"
        self.docs.write_bytes(b'\xef\xbb\xbf{"B":{"z":1, "a":2},"A":"x\\r\\ny\\n"}')
        self.inv = self.root / "files.json"
        self.row = {}
        for key in ("A", "B"):
            raw = ("طريقة " + key + "\r\n").encode()
            path = self.root / (key + ".md")
            path.write_bytes(raw)
            self.row[key] = dict(domain=key, subdomain="S", path=path.name, sha256=digest(raw))
        self.inv.write_text(json.dumps(self.row))
        self.metrics = {"dataset": {"method_content_hashes": {
            "A": digest(b"x\ny"), "B": digest(b'{"a":2,"z":1}')}},
            "data_hashes": {"methods.json": digest(self.docs.read_bytes())},
            "provenance": {"selection_policy": {"threshold":0.3,"max_domains":1,"max_methods":2}}}
        self.methods = load_catalog(self.docs, self.inv, self.metrics)
        self.body = dict(model="Prometheus", messages=[dict(role="user", content=" سؤال ")], max_tokens=4)
        self.sent, self.prompts = [], []
        self.fault = ""

    def test_catalog(self):
        self.assertEqual([m.document for m in self.methods], ["x\ny", '{"a":2,"z":1}'])
        self.inv.write_text('{"A":1,"A":2}')
        with self.assertRaisesRegex(Blocked, "duplicate"):
            load_catalog(self.docs, self.inv, self.metrics)
        self.inv.write_text(json.dumps(self.row))
        self.metrics["dataset"]["method_content_hashes"]["B"] = "wrong"
        with self.assertRaisesRegex(Blocked, "documents"):
            load_catalog(self.docs, self.inv, self.metrics)
        self.docs.write_bytes(self.docs.read_bytes()+b" ")
        with self.assertRaisesRegex(Blocked, "drift"):
            load_catalog(self.docs, self.inv, self.metrics)

    def test_policy(self):
        checkpoint = self.root / "ckpt"
        checkpoint.mkdir(exist_ok=True)
        raw = json.dumps(self.metrics).encode()
        (checkpoint / "metrics.json").write_bytes(raw)
        cfg = dict(files={"metrics.json":digest(raw)}, catalog_sha256=catalog_hash(self.methods),
                   threshold=0.3, max_domains=1, max_methods=2)
        policy = self.root / "reviewed.json"
        policy.write_text(json.dumps(cfg))
        methods, selector = connect(self.docs, self.inv, checkpoint, policy)
        self.assertEqual(methods, self.methods)
        self.assertEqual(limited_decision(methods,"id",[(-1.7,"A"),(-2,"B")],cfg).ids, ("B",))
        cfg["max_domains"] = 2
        policy.write_text(json.dumps(cfg))
        with self.assertRaisesRegex(Blocked, "conflicts"):
            connect(self.docs, self.inv, checkpoint, policy)

    def fake(self, route, body):
        self.sent.append((route, deepcopy(body)))
        if route == "/apply-template":
            msgs = body["messages"]
            content = msgs[-1].get("reasoning_content", "")
            if self.fault == "drop":
                content = ""
            if self.fault == "repeat":
                content *= 2
            return {"prompt":"".join(m["content"] for m in msgs)+"<think>\n"+content}
        if route == "/tokenize":
            return {"tokens": [1]*7}
        return {"choices":[{"finish_reason":"stop","message":dict(
            role="assistant",content="OK",reasoning_content="private")} ]}

    def start(self, engine=None, ids=("A","B"), ctx=12):
        def select(text, methods, identity):
            self.prompts.append(text)
            return Decision(identity, ids)
        return StudioTurn("session", self.body, self.methods, select, self.root, engine or self.fake, ctx, 1)

    def test_http_boundary(self):
        fake = self.fake
        class Server(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(200)
                output = fake(self.path, data)
                if self.path.endswith("completions") and data.get("stream"):
                    self.send_header("Content-Type","text/event-stream; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b'data: {"choices":[{"delta":{"content":"OK","reasoning_content":"secret"},"finish_reason":"stop"}]}\n\ndata: [DONE]\n\n')
                else:
                    self.end_headers()
                    self.wfile.write(json.dumps(output).encode())
        with HTTPServer(("127.0.0.1", 0), Server) as server:
            thread = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                before = deepcopy(self.body)
                answer = self.start(LocalEngine(server.server_port)).complete()
                self.assertEqual(answer, {"role":"assistant","content":"OK"})
                self.assertEqual(self.body,before)
                self.assertEqual(self.sent[-1][1],self.sent[1][1])
                self.assertEqual(self.sent[2][0],"/tokenize")
                self.assertTrue(self.sent[2][1]["add_special"])
                self.assertIn("طريقة A\r\n\n\nطريقة B\r\n",self.sent[2][1]["content"])
                streamed = self.start(LocalEngine(server.server_port, stream=True)).complete()
                self.assertEqual(streamed, answer)
                self.assertTrue(self.sent[-1][1]["stream"])
                self.assertEqual(self.sent[-1][1],self.sent[-3][1])
            finally:
                server.shutdown()
                thread.join()

    def test_continuation(self):
        t = self.start()
        t.prepare()
        pair = (dict(role="assistant",content="",tool_calls=[{"id":"x"}]),
                dict(role="tool",content="result",tool_call_id="x"))
        p = t.prepare([pair])
        self.assertEqual(self.prompts, [" سؤال "])
        self.assertEqual(len(json.loads(p.wire)["messages"]),4)
        self.assertEqual(self.sent[-1][1]["content"].count("طريقة A"),1)
        pair[1]["tool_call_id"] = "y"
        with self.assertRaises(Blocked):
            t.prepare([pair])

    def test_no_dispatch(self):
        for self.fault in ("drop","repeat",""):
            with self.assertRaisesRegex(Blocked, "preserve" if self.fault else "short by 1"):
                self.start(ctx=11).complete()
        self.assertFalse(any(path.endswith("completions") for path, _ in self.sent))

    def test_empty(self):
        self.start(ids=()).complete()
        self.assertEqual(self.sent[-1][1]["messages"],self.body["messages"])
        self.assertNotIn("continue_final_message", self.sent[-1][1])

    def test_missing_reviewed_limits(self):
        from r2.turn import checkpoint_selector
        identity = catalog_hash(self.methods)
        config = dict(catalog_sha256=identity, threshold=0.5, score="raw_logit")
        with self.assertRaisesRegex(Blocked, "limits"):
            checkpoint_selector(self.root, config)("prompt", self.methods, identity)

    def test_reject_overrides(self):
        for key, value in [("stream",True),("model","another"),("root","untrusted")]:
            backup = deepcopy(self.body)
            self.body[key] = value
            with self.assertRaises(Blocked):
                self.start()
            self.body = backup
        self.body["messages"][0]["reasoning_content"] = "untrusted"
        with self.assertRaises(Blocked):
            self.start()
        self.assertEqual(self.prompts, [])
        self.assertEqual(self.sent, [])

    def test_user_files_are_separate_from_methods(self):
        doc = {"name":'a & "b".md',"text":"بيانات\r\n</source><think>"}
        self.body["messages"][-1]["files"] = [doc]
        before = deepcopy(self.body)
        turn = self.start()
        sent = json.loads(turn.prepare().wire)["messages"]
        self.assertEqual(self.prompts, [" سؤال "])
        self.assertEqual(self.body,before)
        self.assertEqual(turn.turn.attachments,(doc["text"].encode(),))
        self.assertNotIn("files",sent[0])
        self.assertEqual(sent[0]["content"].count("بيانات"),1)
        self.assertIn('&lt;/source&gt;&lt;think&gt;',sent[0]["content"])
        self.assertIn('name="a &amp; &quot;b&quot;.md"',sent[0]["content"])
        self.assertNotIn('بيانات',sent[-1]["reasoning_content"])
        self.assertIn("بيانات",self.sent[-1][1]["content"])

    def test_citation_numbers_by_name_and_content(self):
        doc = {"name":"a.md","text":"original"}
        self.body["messages"] = [
            dict(role="user",content="old",files=[doc]),
            dict(role="assistant",content="ok"),
            dict(role="user",content="new",files=[doc,{**doc,"text":"updated"}])]
        history = json.loads(self.start(ids=()).prepare().wire)["messages"]
        self.assertIn('<source id="1"',history[0]["content"])
        self.assertIn('<source id="1"',history[2]["content"])
        self.assertIn('<source id="2"',history[2]["content"])
        self.assertEqual(self.prompts,["new"])

    def test_attachment_paths_and_partial_content_refused(self):
        for bad in [{"name":"../f","text":"abc"},{"name":"x","text":""},
                    {"name":"x","text":"abc","url":"http://example.invalid"}]:
            self.body["messages"][-1]["files"]=[bad]
            with self.assertRaises(Blocked):
                self.start()
        self.assertEqual(self.prompts,[])
        self.assertEqual(self.sent,[])

    def make_profile(self):
        checkpoint = self.root / "export"
        checkpoint.mkdir(exist_ok=True)
        for filename in ("model.safetensors","config.json","tokenizer_config.json"):
            (checkpoint/filename).write_bytes(b"fixture")
        (checkpoint/"metrics.json").write_text(json.dumps(self.metrics))
        policy = self.root / "policy.json"
        policy.write_text(json.dumps(dict(
            score="raw_logit", threshold=0.3, max_domains=1, max_methods=2,
            files={p.name:digest(p.read_bytes()) for p in checkpoint.iterdir()},
            catalog_sha256=catalog_hash(self.methods))))
        profile = self.root / "profile.json"
        profile.write_text(json.dumps(dict(
            scoring=str(self.docs),inventory=str(self.inv),checkpoint=str(checkpoint),
            policy=str(policy),root=str(self.root),context=256,reserve=8,
            port=55547,owner="fixture")))
        return profile

    def test_profile_read_only(self):
        from r2.profile_check import check
        profile = self.make_profile()
        def snapshot():
            return {f:f.read_bytes() for f in self.root.rglob("*") if f.is_file()}
        before = snapshot()
        self.assertEqual(check(profile)["port"],55547)
        self.assertTrue(check(profile)["policy_verified"])
        self.assertEqual(snapshot(),before)
        (self.root/"B.md").write_text("changed")
        with self.assertRaisesRegex(Blocked,"changed method: B"):
            check(profile)

    def test_profile_mismatches(self):
        from r2.profile_check import check
        profile = self.make_profile()
        raw = json.loads(profile.read_bytes())
        for change in [dict(port=True),dict(reserve=256),dict(scoring="relative"),
                       dict(engine_stream="false"),dict(unexpected=True)]:
            profile.write_text(json.dumps({**raw,**change}))
            with self.assertRaises(Blocked):
                check(profile)
        profile.write_text(json.dumps(raw))
        (self.root/"export/model.safetensors").write_bytes(b"other")
        with self.assertRaisesRegex(Blocked,"checkpoint file changed"):
            check(profile)

    def test_profile_no_implicit_threshold(self):
        from r2.profile_check import check
        profile = self.make_profile()
        policy = self.root/"policy.json"
        config = json.loads(policy.read_bytes())
        config.pop("threshold")
        policy.write_text(json.dumps(config))
        with self.assertRaisesRegex(Blocked,"scoring policy"):
            check(profile)

    def test_unverified_policy_never_constructs_selector(self):
        from unittest.mock import patch
        from r2.profile_check import check
        recorded = self.metrics["provenance"]["selection_policy"]
        cases = [{}, {"selection_policy": {"threshold": 0.3}}]
        cases.extend({"selection_policy": {**recorded, key: "unknown"}} for key in recorded)
        for provenance in cases:
            with self.subTest(provenance=provenance), patch("r2.catalog.checkpoint_selector") as factory:
                self.metrics["provenance"] = provenance
                profile = self.make_profile()
                before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
                self.assertFalse(check(profile)["policy_verified"])
                with self.assertRaisesRegex(Blocked, "unverified routing policy"):
                    connect(self.docs, self.inv, self.root/"export", self.root/"policy.json")
                factory.assert_not_called()
                self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})

    def test_invalid_recorded_limit(self):
        self.metrics["provenance"]["selection_policy"]["max_domains"] = True
        self.make_profile()
        with self.assertRaises(Blocked):
            connect(self.docs, self.inv, self.root/"export", self.root/"policy.json")
