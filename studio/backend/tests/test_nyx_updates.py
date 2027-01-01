"""Exercise the NYX API with real owner and non-owner sessions in a temporary database."""
import importlib.util
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from auth import storage
from auth.authentication import create_access_token

spec = importlib.util.spec_from_file_location(
    "nyx_update_routes", Path(__file__).resolve().parents[1] / "routes/nyx_updates.py"
)
routes = importlib.util.module_from_spec(spec)
spec.loader.exec_module(routes)


class TestUpdatePermissions(unittest.TestCase):
    def test_only_an_authenticated_local_owner_can_schedule(self):
        with TemporaryDirectory() as tmp, patch.object(storage, "DB_PATH", Path(tmp) / "test.db"):
            def login(name):
                storage.create_initial_user(name, secrets.token_urlsafe(36), secrets.token_urlsafe(48))
                return {"Authorization": "Bearer " + create_access_token(name)}

            owner = login(storage.DEFAULT_ADMIN_USERNAME)
            user = login("test-other")
            app = FastAPI()
            app.include_router(routes.router)
            base = "http://127.0.0.1:8899"
            api = "/api/nyx/updates"
            data = {"current": "1" * 40, "target": "2" * 40}
            local = dict(owner, Origin=base)
            with TestClient(app, base_url=base, client=("127.0.0.1", 59244)) as client, \
                 patch.object(routes, "installed_channel") as channel:
                self.assertIn(client.get(api).status_code, [401, 403])
                self.assertEqual(client.get(api, headers=user).status_code, 403)
                proxy = {**owner, "X-Forwarded-For": "127.0.0.1"}
                self.assertEqual(client.get(api, headers=proxy).status_code, 403)
                for headers in (owner, dict(owner, Origin="https://example.invalid")):
                    self.assertEqual(client.post(api + "/queue", headers=headers, json=data).status_code, 403)
                for bad in (dict(data, url="other"), dict(data, target="main")):
                    self.assertEqual(client.post(api + "/queue", headers=local, json=bad).status_code, 422)
                notes = api + "/changelog"
                self.assertIn(client.get(notes, params=data).status_code, [401, 403])
                for denied in (user, proxy):
                    self.assertEqual(client.get(notes, params=data, headers=denied).status_code, 403)
                for bad in (dict(data, current="main"), dict(data, target="../other")):
                    self.assertEqual(client.get(notes, params=bad, headers=owner).status_code, 422)
                channel.assert_not_called()
                with patch.object(routes, "changelog", return_value=[]) as read_notes:
                    response = client.get(notes, params=data, headers=owner)
                    self.assertEqual(response.json(), dict(data, releases=[]))
                    read_notes.assert_called_once_with(channel.return_value, data["current"], data["target"])
                    channel.return_value.queue.assert_not_called()
                channel.return_value.status.return_value = data
                self.assertEqual(client.post(api + "/queue", headers=local, json=data).status_code, 200)
                channel.return_value.queue.assert_called_once_with(data["current"], data["target"], rollback=False)
