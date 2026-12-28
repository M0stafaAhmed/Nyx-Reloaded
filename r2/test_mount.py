import unittest
from unittest.mock import Mock
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from r2.mount import mount
from r2.turn import Blocked


class Mount(unittest.TestCase):
    def setUp(self):
        self.app = FastAPI()
        self.factory = Mock()
        self.subject = "owner"
        def auth():
            if not self.subject:
                raise HTTPException(401)
            return self.subject
        mount(self.app, auth, "owner", self.factory)
        self.url = "/api/nyx/r2/chat/completions"
        self.payload = {"conversation":"chat", "request":{"messages":[]}}

    def post(self, host="127.0.0.1"):
        with TestClient(self.app, client=(host, 12345)) as client:
            return client.post(self.url, json=self.payload)

    def test_denials(self):
        self.assertEqual(self.post("192.0.2.2").status_code,403)
        self.subject = None
        self.assertEqual(self.post().status_code,401)
        self.subject = "guest"
        self.assertEqual(self.post().status_code,403)
        self.subject = "owner"
        self.payload["root"] = "untrusted"
        self.assertEqual(self.post().status_code,422)
        self.factory.assert_not_called()

    def test_release_after_failure(self):
        message = {"role":"assistant","content":"ok"}
        self.factory.return_value.complete.side_effect = [Blocked("missing method"),message]
        self.assertEqual(self.post().status_code,422)
        response = self.post()
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()["choices"][0]["message"],message)
        self.assertEqual(response.headers["cache-control"],"no-store")
