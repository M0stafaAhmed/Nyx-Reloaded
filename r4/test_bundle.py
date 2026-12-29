import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from artifacts import put, method_catalog
from bundle import approve, approved, files, validate
from storage import connect, switch, pointer
from prepare import canonical, digest


class Shadow(unittest.TestCase):
    def test_catalog(self):
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"method.md").write_bytes("مرحبا".encode())
            m=dict(id="A",method_status="verified",file="method.md",title="Test",parent_id="D",cues=[])
            def inventory():
                return method_catalog(p,canonical(dict(subdomains=[m])),lambda *a,**k:{"input_ids":[1,2]})
            self.assertEqual(inventory()["methods"][0]["selector_tokens"],2)
            m["file"]="../other"
            with self.assertRaises(ValueError):
                inventory()

    def test_integrity_and_rollback(self):
        # Structural fixture only. Never copied into Studio.
        with TemporaryDirectory() as tmp:
            p=Path(tmp)
            db=connect(p/"test.sqlite")
            try:
                d=p/"fixture"
                (d/"weights").mkdir(parents=True)
                base=dict(kind="upstream",source="structural test fixture")
                put(d/"run.json",dict(job="test",base=base))
                put(d/"weights/upstream.json",base)
                put(d/"catalog.json",{})
                put(d/"dataset-manifest.json",dict(missing_partitions=[]))
                put(d/"evaluation.json",dict(promotable=True,blocked=[]))
                (d/"weights/heads.safetensors").write_bytes(b"structural fixture")
                put(d/"policy.json",dict(strategy="adaptive/1",weights=digest(b"structural fixture"),
                                        catalog_sha256=digest(b"{}")))
                m=dict(schema="nyx.bundle/1",interface="nyx.decision/1",job="test",files=files(d))
                put(d/"manifest.json",m)
                sha=digest(canonical(m))
                d.rename(p/sha)
                gate=lambda value:approved(db,p,value)
                with self.assertRaises(ValueError):
                    switch(db,0,sha,"fixture",gate)
                approve(db,p/sha,sha,"fixture",lambda root,key:validate(root,key)==m)
                switch(db,0,sha,"fixture",gate)
                self.assertEqual(pointer(db),(1,sha))
                (p/sha/"catalog.json").write_bytes(b"changed")
                with self.assertRaises(ValueError):
                    gate(sha)
                switch(db,1,None,"fixture",gate)
                self.assertEqual(pointer(db),(2,None))
            finally:
                db.close()
