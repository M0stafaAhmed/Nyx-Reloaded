import json
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from native_r4.shadow import preview, Method, Blocked, Selector, digest, supported_scores


class Shadow(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.methods=[]
        for k in ("A","B"):
            raw=("marker-"+k).encode()
            (self.root/k).write_bytes(raw)
            self.methods.append(Method(k,"D",k,k,k,digest(raw),"scope"))
        self.route="selected"
        self.model="clef-ft:fixture"
        self.calls=[]
        self.suffix=""

    def api(self,path,body):
        self.assertEqual(path,"/v1/systemone")
        k,=body["questions"]
        result=dict(type="choice",choice=self.route) if k=="route" else dict(type="noul",noul=0.7)
        return dict(model=self.model,answers={k:result})

    def engine(self,path,body):
        self.calls.append(path)
        if path=="/tokenize":
            self.rendered=body["content"]
            return dict(tokens=[1,2])
        self.assertEqual(path,"/apply-template")
        return dict(prompt="request<think>"+body["messages"][-1].get("reasoning_content","")+self.suffix)

    def probe(self):
        return preview(self.api,self.engine,"clef-ft:fixture",self.methods,self.root,
                       "fixture","request",100,10,20)

    def test_selected(self):
        self.assertEqual(self.probe()["generation_calls"],0)
        self.assertEqual(self.rendered,"request<think>marker-A\n\nmarker-B")

    def test_direct(self):
        self.route="direct"
        self.assertFalse(self.probe()["selected"])
        self.assertEqual(self.rendered,"request<think>")

    def test_bad_binding(self):
        self.model="default"
        with self.assertRaises(Blocked):
            self.probe()
        self.assertFalse(self.calls)

    def test_catalog_wide_yes_is_not_an_instruction_to_load_everything(self):
        for value in (.5001, .8, 1.0):
            scores = {str(i):value for i in range(211)}
            for multiple in (True,False):
                self.assertEqual(supported_scores(scores,multiple),{})

    def test_common_bias_keeps_only_distinct_signal(self):
        scores = {str(i):.70 + i%5*.01 for i in range(211)}
        scores["209"] = .99
        scores["210"] = .99
        for order in (scores, dict(reversed(list(scores.items())))):
            self.assertEqual(supported_scores(order,True),{"209":.99,"210":.99})
            self.assertEqual(supported_scores(order,False),{"209":.99,"210":.99})

    def test_sparse_single_pass_is_preserved_and_no_negatives_are_promoted(self):
        scores = {str(i):.1 for i in range(211)}
        scores.update(A=.51,B=.98,C=.5)
        self.assertEqual(supported_scores(scores,False),dict(A=.51,B=.98))
        self.assertEqual(supported_scores(scores,True),dict(B=.98))
        self.assertFalse(supported_scores(dict.fromkeys(scores,.45),True))
        scores.update(A=.61,B=.27)
        self.assertEqual(supported_scores(scores,False),dict(A=.61))
        self.assertFalse(supported_scores(scores,True))

    def test_window_union_keeps_catalog_order_and_counts_actual_calls(self):
        states = ("first","middle","middle","last")
        calls = []
        def api(path, body):
            state = body["state"]
            key, = body["questions"]
            calls.append((key,state))
            if key == "route":
                self.route = "uncertain" if state == "middle" else "selected"
            result = self.api(path,body)
            if key != "route":
                result["answers"][key]["noul"] = .9 if key=="B" or state=="last" else .5
            return result
        selector = Selector(api,self.model,self.methods,"fixture",plan=lambda text:(states,states))
        req = SimpleNamespace(history=(),attachments=(),prompt="first middle middle last",
                              methods=self.methods,turn_id="t",catalog_sha256="catalog",
                              bundle_sha256=selector.bundle_sha256)
        result = json.loads(selector.select(req))
        self.assertEqual(result["method_ids"],["A","B"])
        self.assertEqual(result["steps"],len(calls))
        self.assertEqual(calls,[("route","first"),("route","middle"),("route","last"),
                                ("A","first"),("B","first"),("A","middle"),("B","middle"),
                                ("A","last"),("B","last")])

    def test_unresolved_fragments_do_not_become_direct(self):
        for outcome in ("direct", "uncertain", "incomplete"):
            def api(path,body):
                self.route = "direct" if body["state"]=="first" else outcome
                return self.api(path,body)
            selector = Selector(api,self.model,self.methods,"fixture",plan=lambda text:(("first","last"),("first last",)))
            req = SimpleNamespace(history=(),attachments=(),prompt="first last",methods=self.methods,
                                  turn_id="t",catalog_sha256="catalog",bundle_sha256=selector.bundle_sha256)
            result = json.loads(selector.select(req))
            self.assertEqual((result["status"],result["method_ids"],result["steps"]),(outcome,[],2))

    def test_early_close(self):
        self.suffix="</think>"
        with self.assertRaises(Blocked):
            self.probe()

    def test_tamper(self):
        (self.root/"A").write_bytes(b"changed")
        with self.assertRaises(Blocked):
            self.probe()
        self.assertFalse(self.calls)
