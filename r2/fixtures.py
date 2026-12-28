"""Test-only provider. Never copied by the Studio overlay."""
import json


class Fixture:
    bundle_sha256 = "a" * 64

    def __init__(self, ids=(), **changes):
        self.ids = ids
        self.changes = changes
        self.requests = []

    def __call__(self, request):
        self.requests.append(request)
        ids = self.ids(request.prompt) if callable(self.ids) else self.ids
        data = dict(schema="nyx.decision/1", turn_id=request.turn_id,
                    catalog_sha256=request.catalog_sha256, bundle_sha256=self.bundle_sha256,
                    method_ids=list(ids), uncovered=[], steps=len(ids)+1,
                    status="selected" if ids else "direct",
                    stop_reason="sufficient" if ids else "no_specialist_needed")
        data.update(self.changes)
        return json.dumps(data)
