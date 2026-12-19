import asyncio
import inspect
import json
from unittest.mock import patch

import httpx
from pydantic import ValidationError

import dify_workflows as d
from tests.support import Case, NOW, ORIGIN, SUMMARY, TOOL, WORKSPACE, cookies, ok


class SessionTests(Case):
    def extra(self, request):
        if request.url.path == "/console/api/agent":
            return ok({"data": [], "has_more": False})
        return super().extra(request)

    def test_form_only_persists_sealed_session(self):
        fields = d.Tools.UserValves.model_json_schema()["properties"]
        self.assertEqual(set(fields), {"EMAIL", "PASSWORD", "DISCONNECT"})
        self.assertEqual(fields["PASSWORD"]["input"]["type"], "password")
        settings = d.Tools.UserValves(EMAIL="person@example.test", PASSWORD=self.password)
        stored = settings.model_dump(exclude_unset=True)
        self.assertEqual(set(stored), {"SESSION"})
        self.assertNotIn(self.password, repr(settings) + json.dumps(stored))
        self.assertNotIn("_fixture_", stored["SESSION"])
        self.assertEqual(self.decrypt(stored["SESSION"])["workspace"], WORKSPACE)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(d.Tools.UserValves(**stored).model_dump(exclude_unset=True), stored)
        reset = d.Tools.UserValves(DISCONNECT=True, **stored)
        self.assertEqual(reset.model_dump(exclude_unset=True), {"SESSION": ""})
        self.assertEqual(len(self.requests), 2)

    def test_rejected_login_does_not_echo_input(self):
        with self.assertRaises(ValidationError) as error:
            d.Tools.UserValves(EMAIL="fail@example.test", PASSWORD=self.password)
        self.assertNotIn(self.password, str(error.exception))
        self.assertNotIn("fail@example", str(error.exception))

    def test_no_encryption_no_login(self):
        with patch.object(d, "_crypto", side_effect=d.Problem("Encryption disabled")):
            with self.assertRaisesRegex(ValidationError, "Encryption disabled"):
                d.Tools.UserValves(EMAIL="person@example.test", PASSWORD=self.password)
        self.assertFalse(self.requests)

    def test_secure_cookie_names(self):
        data = d._tokens(cookies("test", "__Host-"), ORIGIN, WORKSPACE)
        self.assertEqual(data["access_token_until"], NOW + 3600)
        self.assertIn("__Host-access_token=", d._headers(data)["Cookie"])
        self.assertEqual(data["refresh_token_until"], NOW + 30 * 86400)

    def test_allowlist_and_tool_signatures(self):
        methods = [
            (n, f) for n, f in inspect.getmembers(self.client, inspect.ismethod) if not n.startswith("_")
        ]
        self.assertEqual(len(methods), 20)
        for name, method in methods:
            self.assertTrue(inspect.iscoroutinefunction(method))
            self.assertTrue(method.__doc__)
            params = set(inspect.signature(method).parameters)
            self.assertTrue({"__user__", "__id__"} <= params)
            self.assertFalse({"password", "token", "url", "method", "headers"} & params)
            self.assertNotIn(name, ("login", "publish", "delete"))

    async def test_no_session_no_network(self):
        response = await self.call(
            "list_agents", user={"id": "other", "valves": self.store.rows[(TOOL, "person-a")]}
        )
        self.assertIn("sign in", response["error"])
        self.assertFalse(self.requests)

    async def test_refresh_is_lazy_and_coalesced(self):
        self.now += 3299
        self.assertEqual((await self.call("list_agents"))["agents"], [])
        self.assertEqual(len(self.requests), 2)
        self.now += 1
        self.store.rows[(TOOL, "person-a")]["keep"] = True
        first, second = await asyncio.gather(self.call("list_agents"), self.call("list_agents"))
        self.assertEqual(first["agents"], second["agents"])
        rotations = [r for r in self.requests if r.url.path.endswith("refresh-token")]
        self.assertEqual(len(rotations), 1)
        self.assertTrue(self.store.rows[(TOOL, "person-a")]["keep"])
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

    async def test_disconnect_during_refresh_stays_disconnected(self):
        self.now += 3500

        def handler(request):
            if request.url.path.endswith("refresh-token"):
                self.store.rows[(TOOL, "person-a")] = {"SESSION": ""}
            return self.route(request)

        with patch.object(self.transport, "handler", handler):
            result = await self.call("list_agents")
        self.assertIn("changed", result["error"])
        self.assertFalse(self.store.rows[(TOOL, "person-a")]["SESSION"])

    async def test_revoked_refresh_never_replays_password(self):
        self.now += 3500
        with patch.object(self.transport, "handler", return_value=ok({}, 401)) as handler:
            reply = await self.call("list_agents")
        self.assertIn("sign in", reply["error"])
        self.assertEqual(handler.call_count, 1)
        self.assertEqual(handler.call_args.args[0].url.path, "/console/api/refresh-token")
