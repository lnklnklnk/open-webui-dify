import asyncio
import inspect
import json
from unittest.mock import patch

import httpx
from uuid import uuid4

import dify_workflows as d
from tests.support import Case, NOW, ORIGIN, SUMMARY, TOOL, WORKSPACE, cookies, ok


class SessionTests(Case):
    def extra(self, request):
        if request.url.path == "/console/api/agent":
            return ok({"data": [], "has_more": False})
        return super().extra(request)

    async def test_native_login_keeps_settings_and_output_clean(self):
        self.assertFalse(hasattr(d.Tools, "UserValves"))
        result = await self.call("connect_dify")
        self.assertTrue(result["connected"])
        self.assertEqual(self.prompts[-1]["data"]["input"]["type"], "password")
        stored = self.session()
        self.assertEqual(stored["owner"], self.user["id"])
        self.assertEqual(stored["tool"], TOOL)
        self.assertEqual(stored["workspace"], WORKSPACE)
        self.assertIn("_fixture_login", stored["access_token"])
        visible = json.dumps([self.prompts, result, stored])
        self.assertNotIn(self.password, visible)
        self.assertNotIn(self.email, visible)
        self.assertNotIn(b"_fixture_", self.database.read_bytes())
        self.assertNotIn(self.password.encode(), self.database.read_bytes())
        self.assertEqual(self.database.stat().st_mode & 0o077, 0)
        self.assertEqual(len(self.requests), 2)
        self.assertTrue((await self.call("disconnect_dify"))["disconnected"])
        self.assertIn("sign in", (await self.call("list_agents"))["error"])
        self.assertEqual(len(self.requests), 2)

    async def test_rejected_login_does_not_echo_input(self):
        self.email = "fail@example.test"
        before = self.session()
        result = await self.call("connect_dify")
        self.assertNotIn(self.email, json.dumps(result))
        self.assertIn("login failed", result["error"])
        self.assertIn("15 seconds", (await self.call("connect_dify"))["error"])
        self.assertEqual(before, self.session())
        self.assertEqual(len(self.requests), 1)

    async def test_no_encryption_no_login(self):
        with patch.object(d, "_crypto", side_effect=d.Problem("Encryption disabled")):
            self.assertIn("Encryption disabled", (await self.call("connect_dify"))["error"])
        self.assertFalse(self.prompts)
        self.assertFalse(self.requests)

    async def test_wrong_owner_tool_and_stale_generation_cannot_send_any_cookie(self):
        key = TOOL, "person-a"
        revision, blob = d._store().access(key)
        for target, rev in (((TOOL, "other"), revision), (("another", key[1]), revision), (key, uuid4().hex)):
            d._store().access(target, revision=rev, blob=blob)
            raw = await self.client.list_agents(__user__={"id": target[1]}, __id__=target[0])
            self.assertIn("sign in", json.loads(raw)["error"])
        d._store().access(key, revision=revision, blob=self.encrypt(d._tokens(cookies("legacy"), ORIGIN, WORKSPACE)))
        self.assertIn("sign in", (await self.call("list_agents"))["error"])
        self.assertFalse(self.requests)

    async def test_interactive_callback_required_and_cancellation(self):
        async def cancel(event):
            return False
        for callback in (None, cancel):
            for op in ("connect_dify", "disconnect_dify"):
                self.assertIn("error", await self.call(op, __event_call__=callback))
        self.assertFalse(self.requests)
        self.assertIn("_fixture_one", self.session()["access_token"])

    async def test_slow_login_does_not_block_independent_reader(self):
        self.save("person-b", "two")
        started, release = asyncio.Event(), asyncio.Event()

        async def handler(request):
            if request.url.path.endswith("/login"):
                started.set()
                await release.wait()
            return self.route(request)

        with patch.object(self.transport, "handler", handler):
            task = asyncio.create_task(self.call("connect_dify"))
            await asyncio.wait_for(started.wait(), 2)
            try:
                read = await asyncio.wait_for(self.call("list_agents", user={"id": "person-b"}), 1)
                self.assertEqual(read["agents"], [])
                self.assertFalse(task.done())
            finally:
                release.set()
            self.assertTrue((await task)["connected"])

    def test_secure_cookie_names(self):
        data = d._tokens(cookies("test", "__Host-"), ORIGIN, WORKSPACE)
        self.assertEqual(data["access_token_until"], NOW + 3600)
        self.assertIn("__Host-access_token=", d._headers(data)["Cookie"])
        self.assertEqual(data["refresh_token_until"], NOW + 30 * 86400)

    def test_allowlist_and_tool_signatures(self):
        methods = [
            (n, f) for n, f in inspect.getmembers(self.client, inspect.ismethod) if not n.startswith("_")
        ]
        self.assertEqual(len(methods), 23)
        for name, method in methods:
            self.assertTrue(inspect.iscoroutinefunction(method))
            self.assertTrue(method.__doc__)
            params = set(inspect.signature(method).parameters)
            self.assertTrue({"__user__", "__id__", "__event_call__"} <= params)
            self.assertFalse({"password", "token", "url", "method", "headers"} & params)
            self.assertNotIn(name, ("login", "publish", "delete"))

    async def test_no_session_no_network(self):
        response = await self.call(
            "list_agents", user={"id": "other", "valves": {"SESSION": d._store().access((TOOL, "person-a"))[1]}}
        )
        self.assertIn("sign in", response["error"])
        self.assertFalse(self.requests)

    async def test_refresh_is_lazy_and_coalesced(self):
        self.now += 3299
        self.assertEqual((await self.call("list_agents"))["agents"], [])
        self.assertEqual(len(self.requests), 2)
        self.now += 1
        self.user["valves"] = {"keep": True}
        first, second = await asyncio.gather(self.call("list_agents"), self.call("list_agents"))
        self.assertEqual(first["agents"], second["agents"])
        rotations = [r for r in self.requests if r.url.path.endswith("refresh-token")]
        self.assertEqual(len(rotations), 1)
        self.assertEqual(self.user["valves"], {"keep": True})
        self.assertEqual(self.session()["refresh_token_until"], self.now + 30 * 86400)
        for r in self.requests[-4:]:
            self.assertIn("_fixture_rotated", r.headers["cookie"])

    async def test_users_are_isolated(self):
        before = self.session()
        self.now += 10 * 86400
        self.save("person-b", "two")
        await self.call("list_agents", user={"id": "person-b"})
        self.assertIn("_fixture_two", self.requests[-1].headers["cookie"])
        self.assertEqual(self.session(), before)
        await self.call("list_agents")
        self.assertIn("_fixture_rotated", self.requests[-1].headers["cookie"])
        self.assertIn("_fixture_two", self.session("person-b")["access_token"])

    async def test_expired_refresh_prompts_reconnect(self):
        self.now += 31 * 86400
        self.assertIn("sign in", (await self.call("list_agents"))["error"])
        self.assertFalse(self.requests)

    async def test_read_retries_once_on_rejection(self):
        with patch.object(self, "extra", side_effect=[ok({}, 401), ok({"data": []})]):
            self.assertEqual((await self.call("list_agents"))["agents"], [])
        self.assertEqual(len([r for r in self.requests if r.url.path.endswith("refresh-token")]), 1)

    async def test_401_cannot_resume_on_a_newly_connected_account(self):
        def reconnect(request):
            self.save("person-a", "other_account")
            return ok({}, 401)

        with patch.object(self, "extra", side_effect=reconnect):
            result = await self.call("list_agents")
        self.assertIn("changed", result["error"])
        self.assertEqual(len(self.requests), 2)
        self.assertIn("other_account", self.session()["access_token"])

    async def test_no_retry_of_writes_or_redirects(self):
        for code in (401, 403, 307, 503):
            with patch.object(
                self, "extra", return_value=httpx.Response(code, headers={"Location": "https://other.test/"})
            ):
                start = len(self.requests)
                reply = await self.call("create_workflow", "demo")
                self.assertIn(str(code), reply["error"])
                self.assertEqual(len(self.requests) - start, 2)

    async def test_changed_origin_or_workspace_fails_closed(self):
        for attr, value in [
            ("_URL", "https://new.test"),
            ("_URL", "http://dify.test"),
            ("_URL", "https://user@dify.test"),
            ("_WORKSPACE", "not-an-id"),
            ("_WORKSPACE", str(uuid4())),
        ]:
            with patch.object(d, attr, value):
                self.assertIn("error", await self.call("list_agents"))
        self.assertFalse(self.requests)

    async def test_workspace_mismatch_blocks_writes(self):
        with patch.object(self.transport, "handler", return_value=ok({"id": "another-workspace"})) as handler:
            self.assertIn("workspace", (await self.call("create_workflow", "demo"))["error"])
            self.assertEqual(handler.call_count, 1)
            self.assertEqual(handler.call_args.args[0].url.path, SUMMARY)

    async def test_sessions_are_hidden_in_errors(self):
        with patch.object(self, "extra", return_value=ok({"message": self.session()["access_token"]}, 400)):
            self.assertIn("error", await self.call("list_agents"))

    async def test_parallel_rotation_during_actual_network_wait(self):
        self.now += 3500
        started = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def handler(request):
            if request.url.path.endswith("refresh-token"):
                calls.append(request)
                started.set()
                await release.wait()
            return self.route(request)

        with patch.object(self.transport, "handler", handler):
            first = asyncio.create_task(self.call("list_agents"))
            await asyncio.wait_for(started.wait(), timeout=3)
            other = asyncio.create_task(self.call("list_agents"))
            await asyncio.sleep(0)
            release.set()
            result = await asyncio.gather(first, other)
        self.assertEqual(len(calls), 1)
        self.assertEqual([x.get("agents") for x in result], [[], []])

    async def test_disconnect_or_new_login_wins_before_refresh_commit(self):
        original = d.Sessions.replace
        for op in ("disconnect_dify", "connect_dify"):
            self.save("person-a", "one")
            self.now += 3500
            started, release = asyncio.Event(), asyncio.Event()

            async def delay(sessions, session, expected):
                if session and "rotated" in session["access_token"]:
                    started.set()
                    await release.wait()
                await original(sessions, session, expected)

            with patch.object(d.Sessions, "replace", delay):
                task = asyncio.create_task(self.call("list_agents"))
                await asyncio.wait_for(started.wait(), 2)
                try:
                    self.assertNotIn("error", await self.call(op))
                finally:
                    release.set()
                self.assertIn("changed", (await task)["error"])
                if op == "disconnect_dify":
                    self.assertFalse(d._store().access((TOOL, "person-a"))[1])
                else:
                    self.assertIn("_fixture_login", self.session()["access_token"])

    async def test_revoked_refresh_never_replays_password(self):
        self.now += 3500
        with patch.object(self.transport, "handler", return_value=ok({}, 401)) as handler:
            reply = await self.call("list_agents")
        self.assertIn("sign in", reply["error"])
        self.assertEqual(handler.call_count, 1)
        self.assertEqual(handler.call_args.args[0].url.path, "/console/api/refresh-token")
