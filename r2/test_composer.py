"""Cross-language boundary test. Requires Node 24 and the Python test dependencies."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from r2.mount import mount
from r2.studio import StudioTurn
from r2.turn import Method, digest
from r2.fixtures import Fixture


class Composer(unittest.TestCase):
    def test_two_turns(self):
        calls, sent = [], []
        marker = "SYNTHETIC_METHOD_791"
        app = FastAPI()

        def select(text):
            calls.append(text)
            return ("A",) if len(calls) == 1 else ()

        def engine(path, body):
            if path == "/apply-template":
                messages = body["messages"]
                return {"prompt": "".join(m["content"] for m in messages)
                        + "<think>" + messages[-1].get("reasoning_content", "")}
            if path == "/tokenize":
                return {"tokens": [1, 2, 3]}
            self.assertEqual(path, "/v1/chat/completions")
            sent.append(body)
            return {"choices": [{"finish_reason":"stop", "message":{
                "role":"assistant", "content":"OK", "reasoning_content":"PRIVATE"}}]}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "A.md").write_bytes(marker.encode())
            method = Method("A","D","S","doc","A.md",digest(marker.encode()))
            def factory(conversation, body):
                return StudioTurn(conversation, body, [method], Fixture(select), root, engine, 128, 16)

            mount(app, lambda: "owner", "owner", factory)
            history = []
            with TestClient(app, client=("127.0.0.1", 4321)) as client:
                for prompt in ["  سؤال أول\n", "follow up"]:
                    history.append({"role":"user","content":prompt})
                    payload = self.js("""
                      import {compose,originalPrompt} from './nyx-turn.ts';
                      const prompt = originalPrompt(input);
                      console.log(compose({messages:input, model:'Prometheus',max_tokens:32},'c',prompt));
                    """, history)
                    reply = client.post("/api/nyx/r2/chat/completions", json=payload)
                    self.assertEqual(reply.status_code, 200)
                    self.assertEqual(reply.headers["X-NYX-Decision"], "selected" if len(calls)==1 else "direct")
                    replay = client.post("/api/nyx/r2/chat/completions", json=payload)
                    self.assertEqual(replay.status_code, 409)
                    chunks = self.js("""
                      import {nyxReply} from './nyx-turn.ts';
                      const post = async () => Response.json(input);
                      console.log(JSON.stringify(await Array.fromAsync(
                        nyxReply(post,'{}',new AbortController().signal,()=>true))));
                    """, reply.json())
                    self.assertEqual(len(chunks),1)
                    history.append({"role":"assistant","content":chunks[0]["choices"][0]["delta"]["content"]})
                    # Simulate a JSON transcript round trip, never Studio's actual database.
                    history = json.loads(json.dumps(history))
            self.assertEqual(calls, ["  سؤال أول\n", "follow up"])
            self.assertEqual(len(sent), 2)
            self.assertEqual(sent[0]["messages"][-1]["reasoning_content"],marker)
            self.assertEqual(sent[1]["messages"],history[:-1])
            self.assertNotIn(marker,json.dumps(history))
            self.assertNotIn("PRIVATE",json.dumps(history))

    def js(self, program, data):
        code = 'import fs from "node:fs"; const input=JSON.parse(fs.readFileSync(0,"utf8"));\n' + program
        return json.loads(subprocess.check_output(
            ["node", "--input-type=module", "-e", code], cwd=Path(__file__).parent,
            input=json.dumps(data).encode(), timeout=15))
