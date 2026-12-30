import tempfile
import unittest
from pathlib import Path
from native_r4.shadow import preview, Method, Blocked, digest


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

    def test_early_close(self):
        self.suffix="</think>"
        with self.assertRaises(Blocked):
            self.probe()

    def test_tamper(self):
        (self.root/"A").write_bytes(b"changed")
        with self.assertRaises(Blocked):
            self.probe()
        self.assertFalse(self.calls)
