import asyncio
import inspect
import json
from unittest.mock import patch
from uuid import uuid4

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

    async def test_sign_in_and_disconnect_in_personal_valves_without_chat(self):
        key = TOOL, self.user["id"]
        settings = d.Tools.UserValves(EMAIL=self.email, PASSWORD=self.password)
        self.store.rows[key] = settings.model_dump(exclude_unset=True)
        result = await self.call("list_agents", __event_call__=None)
        self.assertEqual(result["agents"], [])
        self.assertIn("_fixture_login", self.requests[-1].headers["cookie"])
        self.assertFalse(self.prompts)
        self.assertNotIn(self.store.rows[key]["SESSION"], json.dumps(result))
        self.store.rows[key] = d.Tools.UserValves(DISCONNECT=True).model_dump(exclude_unset=True)
        calls = len(self.requests)
        self.assertIn("Valves", (await self.call("list_agents"))["error"])
        self.assertEqual(calls, len(self.requests))

    async def test_existing_2x_session_reused_without_login(self):
        legacy = self.encrypt(d._tokens(cookies("legacy"), ORIGIN, WORKSPACE))
        self.store.rows[(TOOL, self.user["id"])] = {"SESSION": legacy}
        self.assertEqual((await self.call("list_agents"))["agents"], [])
        self.assertTrue(all(r.method == "GET" for r in self.requests))
        self.assertIn("_fixture_legacy", self.requests[-1].headers["cookie"])
        self.assertFalse(self.prompts)

    async def test_settings_are_scoped_to_the_tool(self):
        result = await self.client.list_agents(__user__=self.user, __id__="another_tool")
        self.assertIn("Valves", json.loads(result)["error"])
        self.assertFalse(self.requests)

    def test_login_rejects_bad_workspace_large_body_or_transport_error(self):
        for response in (ok({"id": str(uuid4())}), httpx.Response(200, content=b"x" * (d._MAX_JSON + 1)),
                         httpx.ReadTimeout(self.password)):
            with self.subTest(response=type(response).__name__):
                with patch.object(self.transport, "handler", side_effect=[cookies("login"), response]):
                    with self.assertRaises(ValidationError) as error:
                        d.Tools.UserValves(EMAIL=self.email, PASSWORD=self.password)
                self.assertNotIn(self.password, str(error.exception))
                self.assertNotIn(self.email, str(error.exception))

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

    async def test_disconnect_or_new_login_during_refresh_is_detected(self):
        key = TOOL, self.user["id"]
        for disconnect in (True, False):
            with self.subTest(disconnect=disconnect):
                self.save("person-a", "one")
                self.now += 3500
                started, release = asyncio.Event(), asyncio.Event()

                async def wait_for_refresh(request):
                    if request.url.path.endswith("refresh-token"):
                        started.set()
                        await release.wait()
                    return self.route(request)

                with patch.object(self.transport, "handler", wait_for_refresh):
                    task = asyncio.create_task(self.call("list_agents"))
                    await asyncio.wait_for(started.wait(), 2)
                    try:
                        if disconnect:
                            self.store.rows[key] = d.Tools.UserValves(DISCONNECT=True).model_dump()
                        else:
                            self.save("person-a", "new_login")
                    finally:
                        release.set()
                    self.assertIn("changed", (await task)["error"])
                if disconnect:
                    self.assertFalse(self.store.rows[key]["SESSION"])
                else:
                    self.assertIn("_fixture_new_login", self.session()["access_token"])

    async def test_revoked_refresh_never_replays_password(self):
        self.now += 3500
        with patch.object(self.transport, "handler", return_value=ok({}, 401)) as handler:
            reply = await self.call("list_agents")
        self.assertIn("sign in", reply["error"])
        self.assertEqual(handler.call_count, 1)
        self.assertEqual(handler.call_args.args[0].url.path, "/console/api/refresh-token")
