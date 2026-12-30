import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from nyx_prepare import canonical, configure, sources, materialize, parse

ID="SUB-048-01"


class CatalogTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name)
        self.reg=self.folder/"reg.json"
        self.methods=self.folder/"methods.json"
        self.profile=self.folder/"nyx_sources.json"
        self.entry=dict(id=ID,title="Example",method_status="verified")
        self.reg.write_bytes(canonical(dict(subdomains=[self.entry])))
        self.methods.write_bytes(canonical({ID:"Example: Full scope"}))
        self.profile.write_bytes(canonical(configure(self.reg,self.methods)))

    @patch.dict("os.environ",NYX_R4_MODE="description")
    def test_description_and_drift(self):
        cat,data,meta=sources(self.folder)
        row=dict(state="abc",questions={ID:dict(type="noul",instructions="Original")},gold={ID:False})
        before=canonical(row)
        enriched=materialize(row,meta["mode"],cat,data)
        self.assertIn("Full scope",enriched["questions"][ID]["instructions"])
        self.assertEqual(before,canonical(row))
        self.methods.write_bytes(canonical({ID:"Example: Replacement"}))
        with self.assertRaisesRegex(ValueError,"changed"):
            sources(self.folder)

    @patch.dict("os.environ",NYX_R4_MODE="original")
    def test_refresh_without_legacy_cache(self):
        (self.folder/"nyx_catalog.json").write_text("{}")
        self.assertIn(ID,sources(self.folder)[0])
        self.reg.write_bytes(canonical(dict(subdomains=[dict(self.entry,id="SUB-101-01")])))
        self.assertNotIn(ID,sources(self.folder)[0])

    def test_bad_registry(self):
        for entries in [[self.entry,self.entry],[dict(self.entry,method_status="pending")]]:
            self.reg.write_bytes(canonical(dict(subdomains=entries)))
            with self.assertRaises(ValueError):
                configure(self.reg)

    def test_messages(self):
        q=dict(type="choice",instructions="route",criteria=dict.fromkeys(
            ("direct","selected","incomplete","uncertain"),"choice"))
        for cat,kind,value,error in [({},"noul",True,"absent"),({ID:"A"},"bool",True,"noul"),
                                    ({ID:"A"},"noul","true","JSON true")]:
            x=dict(state="x",questions={"route":q,ID:dict(type=kind,instructions="check")},
                   gold={"route":"selected",ID:value})
            with self.assertRaisesRegex(ValueError,error):
                parse(canonical(x),cat)
