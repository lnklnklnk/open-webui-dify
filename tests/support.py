"""In-memory substitutes for WebUI settings and the Dify transport."""

import base64
import inspect
import tempfile
from pathlib import Path
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from cryptography.fernet import Fernet

import dify_workflows as d

ORIGIN = "https://dify.test"
WORKSPACE, APP, AGENT, INLINE, SNAPSHOT, RUN = [str(uuid4()) for _ in range(6)]
TOOL = "dify_workflows"
NOW = 2_000_000_000
APP_PATH = "/console/api/apps/" + APP
DRAFT = APP_PATH + "/workflows/draft"
SUMMARY = "/console/api/workspaces/current/summary"
PROVIDER = "vendor/plugin/provider"
AsyncHTTP = httpx.AsyncClient
SyncHTTP = httpx.Client


def ok(data, status=200):
    return httpx.Response(status, json=data)


def stream(*items):
    return httpx.Response(
        200,
        headers={"content-type": "text/event-stream; charset=utf-8"},
        text="".join("data: " + json.dumps(item) + "\n\n" for item in items),
    )


def cookies(seq, prefix=""):
    values = [(key, 2592000 if key == "refresh_token" else 3600) for key in d._COOKIE_KEYS]
    return httpx.Response(
        200,
        json={"result": "success"},
        headers=[
            ("set-cookie", f"{prefix}{key}={key}_fixture_{seq}; Max-Age={age}; Secure; Path=/")
            for key, age in values
        ],
    )


class Case(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.now = NOW
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "sessions.sqlite3"
        self.prompts = []
        self.email = "person@example.test"
        self.crypto = Fernet(Fernet.generate_key())
        self.user = {"id": "person-a"}
        self.client = d.Tools()
        self.transport = httpx.MockTransport(self.route)
        self.password = uuid4().hex
        for p in [
            patch.object(d, "_URL", ORIGIN),
            patch.object(d, "_WORKSPACE", WORKSPACE),
            patch.object(d, "_CA", ""),
            patch.object(d, "_clock", lambda: self.now),
            patch.object(d, "_crypto", lambda: (self.encrypt, self.decrypt)),
            patch.object(d, "_session_file", lambda: self.database),
            patch.object(d, "_LOGIN_AFTER", {}),
            patch.object(d, "_PERMISSIONS", {"read", "edit", "run", "register"}),
            patch.object(d.httpx, "Client", lambda **kw: SyncHTTP(transport=self.transport, **kw)),
            patch.object(d.httpx, "AsyncClient", lambda **kw: AsyncHTTP(transport=self.transport, **kw)),
        ]:
            p.start()
            self.addCleanup(p.stop)
        self.save("person-a", "one")

    def encrypt(self, obj):
        return self.crypto.encrypt(json.dumps(obj).encode()).decode()

    def decrypt(self, blob):
        return json.loads(self.crypto.decrypt(blob.encode()))

    def save(self, uid, seq):
        revision = uuid4().hex
        key = TOOL, uid
        blob = d._seal(d._tokens(cookies(seq), ORIGIN, WORKSPACE), key, revision)
        d._store().access(key, revision=revision, blob=blob)

    def session(self, uid="person-a"):
        key = TOOL, uid
        revision, blob = d._store().access(key)
        return d._open(blob, ORIGIN, WORKSPACE, key, revision)

    async def confirm(self, event):
        self.prompts.append(event)
        if event["type"] == "input":
            return self.password if event["data"]["input"]["type"] == "password" else self.email
        return True

    def route(self, request):
        self.requests.append(request)
        self.assertEqual(request.url.host, "dify.test")
        self.assertEqual(request.url.scheme, "https")
        path = request.url.path
        if path == "/console/api/login":
            data = json.loads(request.content)
            self.assertEqual(base64.b64decode(data["password"]).decode(), self.password)
            if data["email"] == "fail@example.test":
                return ok({"message": self.password}, 403)
            return cookies("login")
        if path == "/console/api/refresh-token":
            self.assertNotIn("access_token=", request.headers["cookie"])
            self.assertIn("refresh_token=", request.headers["cookie"])
            return cookies("rotated")
        if path.startswith("/console/api/"):
            self.assertIn("access_token=", request.headers["cookie"])
            self.assertIn("x-csrf-token", request.headers)
            self.assertNotIn("refresh_token=", request.headers["cookie"])
        if path == SUMMARY:
            return ok({"id": WORKSPACE})
        if path == APP_PATH:
            return ok({"id": APP, "mode": "workflow"})
        return self.extra(request)

    def extra(self, request):
        raise AssertionError("Unexpected call to " + request.url.path)

    async def call(self, name, *args, user=None, **kw):
        method = getattr(self.client, name)
        params = inspect.signature(method)
        if "details" in params.parameters and "details" not in params.bind_partial(*args, **kw).arguments:
            kw["details"] = True
        kw.setdefault("__event_call__", self.confirm)
        raw = await method(*args, __id__=TOOL, __user__=user or self.user, **kw)
        self.assertNotIn(self.password, raw)
        self.assertNotIn("_fixture_", raw)
        return json.loads(raw)
