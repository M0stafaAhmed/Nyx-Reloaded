import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from native_r4 import chat
from r2.turn import Method, digest


class Chat(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cache=tempfile.TemporaryDirectory()
        self.addCleanup(self.cache.cleanup)
        self.cp=NS(name="clef-ft:one",source=self.cache.name,layout="clef")
        raw=b"trusted procedure"
        Path(self.cache.name,"m.md").write_bytes(raw)
        self.method=method=Method("M","D","S","title","m.md",digest(raw),"title: trusted scope. More details.")
        self.engine=NS(context_length=1000,_llama_post_json=self.render)
        self.event=Event()
        self.calls=[]
        self.route="selected"
        async def decide(cp,state,q):
            k,=q
            self.calls.append((cp.name,k,state))
            a=dict(type="choice",choice=self.route) if k=="route" else dict(type="noul",noul=.8)
            return dict(model=cp.name,answers={k:a})
        async def disconnected():
            return False
        self.req=NS(is_disconnected=disconnected)
        api=NS(catalog=NS(default_checkpoint=lambda:self.cp,Checkpoint=NS),
               QuestionIn=NS(model_validate=lambda x:x),_decide=decide)
        for ctx in (
            patch.dict(os.environ,NYX_CHAT="1",NYX_METHOD_REPO="fixture"),
            patch.dict(sys.modules,{"routes":NS(systemone=api),
                "utils":NS(systemone_settings=NS(get_enabled=lambda:True)),
                "utils.account_context":NS(is_owner_context=lambda:True)}),
            patch.object(chat,"catalog_files",return_value=(self.cache,(method,))),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        self.body=dict(messages=[dict(role="user",content="request")],stream=True,max_tokens=60)
        self.close=False

    def render(self,path,body):
        if path=="/tokenize":
            return dict(tokens=[1,2,3])
        self.assertEqual(path,"/apply-template")
        tail=body["messages"][-1].get("reasoning_content","")
        return dict(prompt="request<think>"+tail+("</think>" if self.close else ""))

    async def bind(self):
        return await chat.bind(self.engine,self.body["messages"],self.req,self.event,True)

    async def test_selected_tools_and_switch(self):
        apply=await self.bind()
        for stream in (True,False):
            body=dict(self.body,stream=stream,tools=[{"type":"function"}])
            out=apply(self.engine,body,self.event)
            self.assertEqual(out["messages"][-1]["reasoning_content"],"trusted procedure")
            self.assertEqual(len(body["messages"]),1)
            self.assertEqual(out["tools"],body["tools"])
            self.assertEqual(out["stream"],stream)
            self.assertIs(apply(self.engine,out,self.event),out)
        self.assertEqual(len(self.calls),2)
        self.cp=NS(name="clef-ft:two",source=self.cache.name,layout="clef")
        self.route="direct"
        self.assertIsNone(await self.bind())
        self.assertEqual(self.calls[-1],("clef-ft:two","route","request"))

    async def test_cancel(self):
        apply=await self.bind()
        self.event.set()
        with self.assertRaises(RuntimeError):
            apply(self.engine,self.body,self.event)

    async def test_template_failure(self):
        apply=await self.bind()
        self.close=True
        with self.assertLogs("nyx.chat",level="WARNING"):
            self.assertIs(apply(self.engine,self.body,self.event),self.body)

    async def test_unavailable(self):
        with patch.object(sys.modules["routes"].systemone,"_decide",side_effect=TimeoutError):
            with self.assertLogs("nyx.chat",level="WARNING"):
                self.assertIsNone(await self.bind())

    async def test_disabled(self):
        with patch.dict(os.environ,NYX_CHAT="0"):
            self.assertIsNone(await self.bind())
        self.assertEqual(self.calls,[])

    async def test_loading_retry(self):
        api=sys.modules["routes"].systemone
        original=api._decide
        busy=Exception()
        busy.status_code=503
        busy.detail={"error_type":"model_loading"}
        async def cold(*args):
            api._decide=original
            raise busy
        api._decide=cold
        with patch.object(asyncio,"sleep") as wait:
            self.assertIsNotNone(await self.bind())
            wait.assert_awaited_once_with(2)

    async def test_compact_candidate(self):
        with patch.object(chat,"check_length",side_effect=[None,chat.TooLong(),None]) as check:
            self.assertIsNotNone(await self.bind())
            self.assertEqual(check.call_args.args[1],"request")
            self.assertEqual(check.call_args.args[2]["M"]["instructions"],
                             "Is this method necessary for the request?\ntitle: trusted scope.")

    def small_encoder(self):
        # 32 usable positions. The route leaves 20 and a title leaves 24.
        config = dict(model_type="xlm-roberta", max_position_embeddings=34, pad_token_id=1)
        Path(self.cache.name,"config.json").write_text(json.dumps(config))

        def tokenizer(text, **kwargs):
            return NS(input_ids=list(text))

        def encode(tok, record, max_length):
            key, = record["questions"]
            instructions = record["questions"][key]["instructions"]
            fixed = 12 if key == "route" else (
                8 if instructions.endswith("\ntitle") else 22 if "More details." in instructions else 16)
            size = fixed + len(tok(record["state"]).input_ids)
            return NS(input_ids=range(min(max_length, size)))
        return patch.object(chat, "encoder", return_value=(encode, tokenizer))

    async def test_route_limit_and_one_past_it(self):
        with self.small_encoder():
            for n in (20, 21):
                self.calls.clear()
                text = "abcdefghijklmnopqrstu"[:n]
                self.body["messages"][-1]["content"] = text
                self.assertIsNotNone(await self.bind())
                routes = [s for _, k, s in self.calls if k == "route"]
                self.assertEqual(len(routes), 1 if n == 20 else 2)
                self.assertTrue(all(len(s) <= 20 for s in routes))
                method_states = [s for _, k, s in self.calls if k == "M"]
                self.assertEqual(len(method_states),2)
                self.assertTrue(all(len(s)<=12 for s in method_states))
                self.assertTrue(text.startswith(method_states[0]) and text.endswith(method_states[-1]))

    async def test_tail_only_request_preserves_native_history_and_full_input(self):
        text = "أول الرسالة\n" + "0123456789" * 6 + " compute END"
        self.body["messages"] = [dict(role="assistant",content="previous turn"),
                                 dict(role="user",content=text)]
        original = deepcopy(self.body)
        api = sys.modules["routes"].systemone
        decide = api._decide

        async def late(cp, state, questions):
            self.route = "selected" if "END" in state else "direct"
            result = await decide(cp,state,questions)
            if "M" in questions:
                result["answers"]["M"]["noul"] = .8 if "END" in state else .1
            return result

        def render(path, body):
            if path == "/tokenize":
                return dict(tokens=[1,2,3])
            return dict(prompt=text+"<think>"+body["messages"][-1].get("reasoning_content",""))

        self.engine._llama_post_json = render
        with self.small_encoder(), patch.object(api,"_decide",late):
            apply = await self.bind()
            result = apply(self.engine,self.body,self.event)
        self.assertEqual(self.body,original)
        self.assertEqual(result["messages"][:-1],original["messages"])
        self.assertEqual(result["messages"][-1]["reasoning_content"],"trusted procedure")
        self.assertTrue(all(state in text and len(state)<=20 for _,_,state in self.calls))
        self.assertGreater(len([1 for _,k,_ in self.calls if k=="M"]),1)
        self.assertIn("END",self.calls[-1][2])

    async def test_window_error_does_not_inject_a_partial_result(self):
        self.body["messages"][0]["content"] = "x"*30+"private tail"
        api = sys.modules["routes"].systemone
        decide = api._decide
        async def failed(cp, state, questions):
            if "tail" in state:
                raise ValueError(state)
            return await decide(cp,state,questions)
        with self.small_encoder(), patch.object(api,"_decide",failed), self.assertLogs("nyx.chat") as logs:
            self.assertIsNone(await self.bind())
        self.assertTrue(self.calls)
        self.assertTrue(all(k=="route" for _,k,_ in self.calls))
        self.assertNotIn("private",str(logs.output))

    async def test_window_cancel_stops_before_next_call(self):
        self.body["messages"][0]["content"] = "a"*26+"b"*25
        api = sys.modules["routes"].systemone
        decide = api._decide
        async def cancelled(cp,state,questions):
            result = await decide(cp,state,questions)
            self.event.set()
            return result
        with self.small_encoder(), patch.object(api,"_decide",cancelled):
            with self.assertRaises(asyncio.CancelledError):
                await self.bind()
        self.assertEqual(len(self.calls),1)

    def test_windows_cover_unicode_without_gaps_or_stalling(self):
        for text in ("العربيّ🦋\r\nأ" * 30, "x"*600, "a. b. c. "*35, " " * 200 + "end"):
            # Use a separate cost function to model variable-width tokenization.
            count = lambda s: len(s.encode())
            covered = 0
            for start, end in chat._window_spans(text, 23, count):
                self.assertLessEqual(count(text[start:end]),23)
                self.assertTrue(0<=start<=covered<end)
                covered = end
            self.assertEqual(covered,len(text))
        with self.assertRaises(chat.TooLong):
            list(chat._window_spans("🦋", 1, count))

    async def test_method_windows_preserve_scope_and_train_format(self):
        self.body["messages"][0]["content"] = "first task\r\n\r\nnext task\n\nfinal goal"
        api = sys.modules["routes"].systemone
        decide = api._decide
        seen = []
        async def inspect(cp,state,questions):
            if "M" in questions:
                seen.append((state,questions["M"]["instructions"]))
            return await decide(cp,state,questions)
        with self.small_encoder(), patch.object(api,"_decide",inspect):
            self.assertIsNotNone(await self.bind())
        self.assertEqual([s for s,_ in seen],["first task","next task","final goal"])
        self.assertTrue(all(q.startswith("Is this method necessary for the request?\ntitle: trusted scope.")
                            for _,q in seen))

    async def test_context_pressure_keeps_complete_highest_scoring_files(self):
        from dataclasses import replace
        methods = []
        values = {"A":.67, "B":.94, "C":.83}
        for key in values:
            raw = ("reference-"+key).encode()
            Path(self.cache.name,key).write_bytes(raw)
            methods.append(replace(self.method,id=key,path=key,sha256=digest(raw)))
        api = sys.modules["routes"].systemone
        decide = api._decide
        async def ranked(cp,state,questions):
            result = await decide(cp,state,questions)
            key, = questions
            if key in values:
                result["answers"][key]["noul"] = values[key]
            return result
        with patch.object(chat,"catalog_files",return_value=(self.cache,tuple(methods))), \
                patch.object(api,"_decide",ranked):
            apply = await self.bind()
        original = deepcopy(self.body)
        def render(path,body):
            if path=="/tokenize":
                return dict(tokens=[0]*(body["content"].count("reference-")*30))
            return self.render(path,body)
        self.engine._llama_post_json = render
        for context, count in ((120,2),(90,1),(150,3),(120,2)):
            self.engine.context_length = context
            result = apply(self.engine,self.body,self.event)
            self.assertEqual(result["messages"][-1]["reasoning_content"],
                             "\n\n".join("reference-"+k for k in "BCA"[:count]))
            self.assertEqual(result["max_tokens"],60)
            self.assertEqual(result["messages"][:-1],original["messages"])
            self.assertEqual(self.body,original)
        self.engine.context_length = 89
        with self.assertLogs("nyx.chat",level="WARNING") as logs:
            self.assertIs(apply(self.engine,self.body,self.event),self.body)
        self.assertIn("context short",logs.output[0])

    async def test_211_tied_votes_cannot_load_catalog_or_log_user_text(self):
        from dataclasses import replace
        methods = tuple(replace(self.method,id=f"M{i}",path=f"{i}.md") for i in range(211))
        self.body["messages"][0]["content"] = "private input"
        with patch.object(chat,"catalog_files",return_value=(self.cache,methods)), \
                patch("r2.turn.read_method") as read, self.assertLogs("nyx.chat") as logs:
            self.assertIsNone(await self.bind())
        self.assertEqual(len(self.calls),212)
        read.assert_not_called()
        self.assertIn("uncertain / low_confidence",logs.output[0])
        self.assertNotIn("private input",str(logs.output))

    def test_compaction_cannot_replace_description_with_bare_title(self):
        with patch.object(chat,"check_length",side_effect=chat.TooLong()) as probe:
            with self.assertRaises(chat.TooLong):
                chat.compact_question(self.cp,"request",self.method)
        self.assertTrue(probe.call_args_list)
        for call in probe.call_args_list:
            self.assertTrue(call.args[2]["M"]["instructions"].split("title: ")[-1].strip())
            self.assertIn("title: ",call.args[2]["M"]["instructions"])

    async def test_error_origin(self):
        err=Exception("private state")
        err.status_code=503
        err.detail={"error_type":"runtime_error","message":"private state"}
        with patch.object(sys.modules["routes"].systemone,"_decide",side_effect=err):
            with self.assertLogs("nyx.chat",level="WARNING") as logs:
                self.assertIsNone(await self.bind())
            self.assertIn("route | Decision API | Exception | HTTP 503 runtime_error",logs.output[0])
            self.assertNotIn("private state",logs.output[0])

    async def test_clef_gpu_diagnosis_keeps_api_text_private(self):
        api=sys.modules["routes"].systemone
        api.catalog.CLEF_NEEDS_GPU="private device information"
        for message, expected in [
            (api.catalog.CLEF_NEEDS_GPU, "Clef requires GPU access from PyTorch"),
            ("private path. Set the Decision API runtime to Auto or PyTorch.", "Decision runtime mismatch"),
        ]:
            err=Exception()
            err.status_code=400
            err.detail={"error_type":"api_usage_error","message":message}
            with patch.object(api,"_decide",side_effect=err), self.assertLogs("nyx.chat") as logs:
                self.assertIsNone(await self.bind())
            self.assertIn(expected, logs.output[0])
            self.assertNotIn("private", logs.output[0])

    async def test_native_template_variants(self):
        for kind in ("reasoning-open","explicit-open","header","eos","closed","duplicate","changed"):
            def template(path,body):
                if path=="/tokenize":
                    return {"tokens":[1,2,3]}
                last=body["messages"][-1]
                text="request<think>\n"
                if last["role"]=="assistant":
                    if kind=="explicit-open":
                        text="request"+last.get("content","")
                    elif kind=="reasoning-open":
                        text="request"+last.get("reasoning_content","")
                    elif kind in ("header","eos"):
                        self.assertIn("content",last)
                        text="request<|im_start|>assistant\n"+(last["content"] or last.get("reasoning_content",""))
                        if kind=="eos":
                            text+="<|im_end|>"
                    elif kind=="closed":
                        text+="trusted procedure</think>"
                    elif kind=="duplicate":
                        text+="trusted procedure"*2
                    else:
                        text="changed "+text+"trusted procedure"
                return {"prompt":text}
            self.engine._llama_post_json=template
            apply=await self.bind()
            if kind in ("eos","closed","duplicate","changed"):
                with self.assertLogs("nyx.chat",level="WARNING") as logs:
                    self.assertIs(apply(self.engine,self.body,self.event),self.body)
                self.assertIn("method prefill mismatch",logs.output[0])
            else:
                out=apply(self.engine,self.body,self.event)
                prefix="request<|im_start|>assistant\n" if kind=="header" else "request"
                self.assertEqual(template("/apply-template",out)["prompt"],prefix+"<think>\ntrusted procedure")
            self.assertEqual(len(self.body["messages"]),1)

    async def test_template_trims_file_newline(self):
        from dataclasses import replace
        raw=b"trusted procedure\n"
        Path(self.cache.name,"m.md").write_bytes(raw)
        method=replace(self.method,sha256=digest(raw))
        with patch.object(chat,"catalog_files",return_value=(self.cache,(method,))):
            apply=await self.bind()
        def trim(path,body):
            result=self.render(path,body)
            if "prompt" in result:
                result["prompt"]=result["prompt"].rstrip()
            return result
        self.engine._llama_post_json=trim
        out=apply(self.engine,self.body,self.event)
        self.assertEqual(out["messages"][-1]["reasoning_content"],"trusted procedure\n")

    async def test_gemma_native_channel(self):
        for initial in ("", "<|channel>thought\n", "late"):
            for defect in ("", "nested", "closed", "dropped"):
                attempts=[]
                def template(path,body):
                    if path=="/tokenize":
                        self.assertEqual(body["content"],prefix+"<|channel>thought\n"+attempts[-1]["reasoning_content"])
                        return {"tokens":[1,2]}
                    prefix_local=prefix
                    last=body["messages"][-1]
                    if last["role"]!="assistant":
                        return {"prompt":prefix_local+("" if initial=="late" else initial)}
                    attempts.append(last)
                    text=last["reasoning_content"]
                    if defect=="nested":
                        text="<think>"+text
                    if defect=="closed":
                        text+="<channel|>"
                    if defect=="dropped":
                        return {"prompt":prefix_local+text}
                    return {"prompt":prefix_local+"<|channel>thought\n"+text}
                prefix="<|turn>user\nrequest<turn|>\n<|turn>model\n"
                if initial=="late":
                    prefix="request"
                self.engine._llama_post_json=template
                apply=await self.bind()
                if defect:
                    with self.assertLogs("nyx.chat",level="WARNING"):
                        self.assertIs(apply(self.engine,self.body,self.event),self.body)
                else:
                    out=apply(self.engine,self.body,self.event)
                    self.assertTrue(out["continue_final_message"])
                    self.assertFalse(out["add_generation_prompt"])
                    self.assertEqual(out["messages"][-1],attempts[-1])
                last=attempts[-1]
                self.assertEqual(last["content"],"")
                text=last["reasoning_content"]
                self.assertEqual(text.count("trusted procedure"),1)
                if not defect:
                    self.assertIn("trusted procedure\n</method_references>",text)
                    self.assertIn("latest user request",text.split("</method_references>")[-1])
                    self.assertEqual(len(self.body["messages"]),1)

    def test_method_handoff_keeps_original_files(self):
        from r2.studio import gemma_method_context
        files=("## First\nArabic عربي\n","## Second\n[link](doc.md)\n")
        text=gemma_method_context(files)
        self.assertEqual(text.split("<method_references>\n")[1].split("\n</method_references>")[0],"\n\n".join(files))
        self.assertFalse(text.endswith(files[-1]))
