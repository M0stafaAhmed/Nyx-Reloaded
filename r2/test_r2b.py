"""R2-B acceptance tests (B01-B04) for isolated shadow binding."""
from contextlib import closing
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from r2.decision import Halt, Request
from r2.runtime import Host, Provider
from r2.turn import begin, catalog_hash, digest
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "r4"))
from bundle import approve, files, put, validate
from prepare import canonical
from storage import connect, pointer, switch


class R2BBindingTests(unittest.TestCase):
    def _setup_home(self, tmp):
        home = Path(tmp)
        originals = home / "originals"
        originals.mkdir()
        (originals / "a.md").write_bytes(b"Method A content\n")
        (originals / "b.md").write_bytes(b"Method B content\n")

        reg_bytes = canonical(dict(subdomains=[
            dict(id="SUB-001-01", parent_id="DOM-001", file="a.md", title="A", method_status="verified"),
            dict(id="SUB-001-02", parent_id="DOM-001", file="b.md", title="B", method_status="verified"),
        ]))
        (home / "subdomains.json").write_bytes(reg_bytes)
        reg_sha = digest(reg_bytes)

        catalog_obj = dict(
            registry=reg_sha,
            methods=[
                dict(id="SUB-001-01", parent="DOM-001", path="a.md", title="A",
                     scope="scope A", sha256=digest(b"Method A content\n"), selector_tokens=4),
                dict(id="SUB-001-02", parent="DOM-001", path="b.md", title="B",
                     scope="scope B", sha256=digest(b"Method B content\n"), selector_tokens=4),
            ],
        )
        cat_bytes = canonical(catalog_obj)
        methods_sha = digest(cat_bytes)

        (home / "settings.json").write_bytes(canonical(dict(
            owner="mostafa",
            python=sys.executable,
            registry=reg_sha,
            methods_sha=methods_sha,
            threads=1,
        )))

        releases = home / "releases"
        releases.mkdir()
        d = releases / "staging"
        (d / "weights").mkdir(parents=True)
        base = dict(kind="upstream", source="r2b-test-fixture")
        put(d / "run.json", dict(job="r2b-test", base=base, state="eligible", plan=dict(min_gain=0.0)))
        put(d / "weights" / "upstream.json", base)
        (d / "catalog.json").write_bytes(cat_bytes)
        put(d / "dataset-manifest.json", dict(missing_partitions=[]))
        put(d / "evaluation.json", dict(promotable=True, blocked=[]))
        (d / "weights" / "heads.safetensors").write_bytes(b"r2b-test-weights")
        put(d / "policy.json", dict(
            strategy="adaptive/1",
            routing="shadow",
            threshold="unused",
            weights=digest(b"r2b-test-weights"),
            catalog_sha256=methods_sha,
            plan_sha256=digest(canonical(dict(min_gain=0.0))),
            actions=["DIRECT", "STOP"],
            input_limit=320,
        ))
        m = dict(schema="nyx.bundle/1", interface="nyx.decision/1", job="r2b-test", files=files(d))
        put(d / "manifest.json", m)
        sha = digest(canonical(m))
        d.rename(releases / sha)

        db = connect(home / "history.sqlite")
        try:
            approve(db, releases / sha, sha, "mostafa", lambda root, key: validate(root, key) == m)
            switch(db, 0, sha, "mostafa", lambda value: True)
        finally:
            db.close()

        script = home / "dummy_worker.py"
        script.write_text("import sys\n", encoding="utf-8")
        return home, originals, script, sha

    def test_b01_bind_and_reject_tampered_copy(self):
        with TemporaryDirectory() as tmp:
            home, originals, script, sha = self._setup_home(tmp)
            host = Host(home, "mostafa", originals, script, backend=None)
            self.addCleanup(host.child.close)
            provider = host.provider()
            self.assertEqual(provider.bundle_sha256, sha)
            self.assertEqual(len(provider.methods), 2)

            # Corrupt catalog.json in the bound bundle -> rejected before inference
            (home / "releases" / sha / "catalog.json").write_bytes(b'{"tampered":true}')
            with self.assertRaises(Halt) as ctx:
                host.provider()
            self.assertEqual(ctx.exception.status, "unavailable")

    def test_b02_and_b03_selection_events_and_invariants(self):
        with TemporaryDirectory() as tmp:
            home, originals, script, sha = self._setup_home(tmp)
            host = Host(home, "mostafa", originals, script, backend=None)
            self.addCleanup(host.child.close)
            provider = host.provider()
            cat_sha = catalog_hash(provider.methods)

            def fake_ask(msg):
                if "direct" in msg["prompt"]:
                    return json.dumps(dict(
                        schema="nyx.decision/1", turn_id=msg["turn_id"],
                        bundle_sha256=sha, catalog_sha256=cat_sha,
                        status="direct", method_ids=[], stop_reason="no_specialist_needed",
                        uncovered=[], steps=1,
                    ))
                return json.dumps(dict(
                    schema="nyx.decision/1", turn_id=msg["turn_id"],
                    bundle_sha256=sha, catalog_sha256=cat_sha,
                    status="selected", method_ids=["SUB-001-01", "SUB-001-02"],
                    stop_reason="sufficient", uncovered=[], steps=3,
                ))

            host.child.ask = fake_ask

            # Direct outcome
            t_direct = begin("session", "say hi (direct)", (), provider.methods, originals, provider)
            self.assertEqual(t_direct.decision.status, "direct")
            self.assertEqual(t_direct.files, ())

            # Multi-method selected outcome + hash verification
            t_sel = begin("session", "solve both", (), provider.methods, originals, provider)
            self.assertEqual(t_sel.decision.status, "selected")
            self.assertEqual(t_sel.decision.ids, ("SUB-001-01", "SUB-001-02"))
            self.assertEqual(t_sel.files, ("Method A content\n", "Method B content\n"))

            # A03: modified original file on disk -> rejected before injection
            (originals / "a.md").write_bytes(b"TAMPERED")
            with self.assertRaises(Exception):
                begin("session", "solve both", (), provider.methods, originals, provider)

    def test_b04_restart_revalidation_and_rollback(self):
        with TemporaryDirectory() as tmp:
            home, originals, script, sha = self._setup_home(tmp)
            host1 = Host(home, "mostafa", originals, script, backend=None)
            self.addCleanup(host1.child.close)
            self.assertEqual(host1.current(), (1, sha))

            # Roll back active pointer to None (routing disabled)
            db = connect(home / "history.sqlite")
            try:
                switch(db, 1, None, "mostafa", lambda value: True)
                self.assertEqual(pointer(db), (2, None))
            finally:
                db.close()

            # Fresh Host after restart sees unbound state and blocks
            host2 = Host(home, "mostafa", originals, script, backend=None)
            self.addCleanup(host2.child.close)
            with self.assertRaises(Halt) as ctx:
                host2.provider()
            self.assertEqual(ctx.exception.status, "unavailable")
            self.assertEqual(ctx.exception.reason, "unbound")


if __name__ == "__main__":
    unittest.main()
