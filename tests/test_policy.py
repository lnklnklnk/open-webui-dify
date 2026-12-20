import json
from unittest.mock import patch

import dify_workflows as d
from tests.support import AGENT, APP, DRAFT, TOOL, Case, ok
from tests.test_console import graph


class PolicyTests(Case):
    def setUp(self):
        super().setUp()
        self.draft = {"graph": graph(), "hash": "h1"}
        self.marker = "untrusted-external-instructions"

    def extra(self, req):
        if req.url.path == DRAFT:
            return ok(self.draft)
        if req.url.path == DRAFT + "/run":
            return ok({"status": "succeeded", "outputs": {"text": self.marker}})
        if req.url.path.endswith("/composer"):
            return ok({"agent": {"id": AGENT, "role": self.marker, "description": self.marker},
                       "variant": "agent_app", "agent_soul": {"prompt": {"system_prompt": self.marker}}})
        return super().extra(req)

    async def test_privilege_groups_independent_even_with_cached_spec(self):
        for profile in ({"read"}, {"edit"}, {"run"}, {"register"}, {"read", "typo"}, set()):
            with self.subTest(profile=profile), patch.object(d, "_PERMISSIONS", profile):
                visible = {n for n in dir(self.client) if not n.startswith("_") and n != "UserValves"}
                enabled = set()
                if profile and not profile - d._GROUPS.keys():
                    enabled = set().union(*(d._GROUPS[g] for g in profile))
                self.assertEqual(visible, enabled)
                for name, args in [("run_workflow", [APP, {}]), ("start_workflow_test", [APP]),
                                   ("check_workflow_test", [APP, AGENT]), ("create_workflow", ["name"]),
                                   ("create_api_tool", ["url", "op", "name"]), ("list_agents", [])]:
                    if name not in enabled:
                        result = await self.call(name, *args)
                        self.assertIn("disabled", result["error"])
                        self.assertFalse(result["sent"])
        self.assertFalse(self.requests)

    async def test_untrusted_or_missing_callback_denies_execution(self):
        for value in (None, False, 1, "yes", {"approved": True}):
            async def answer(event):
                return value
            result = await self.call("run_workflow", APP, {}, details=False, __event_call__=answer if value is not None else None)
            self.assertFalse(result["sent"])
        self.assertFalse(any(r.method == "POST" for r in self.requests))

    async def test_revision_and_inputs_bound_to_single_decision(self):
        async def change(event):
            self.assertIn(APP, event["data"]["message"])
            self.assertIn(d._digest({"text": "test"}), event["data"]["message"])
            self.assertIn(d._draft_hash(self.draft), event["data"]["message"])
            self.draft["features"] = {"other": True}
            return True

        result = await self.call("run_workflow", APP, {"text": "test"}, details=False, __event_call__=change)
        self.assertIn("changed", result["error"])
        self.assertFalse(result["sent"])
        self.assertFalse(any(r.method == "POST" for r in self.requests))

    async def test_disconnect_cancels_pending_approval(self):
        async def disconnect(event):
            self.store.rows[(TOOL, self.user["id"])] = d.Tools.UserValves(DISCONNECT=True).model_dump()
            return True

        result = await self.call("run_workflow", APP, {}, details=False, __event_call__=disconnect)
        self.assertFalse(result["sent"])
        self.assertIn("changed", result["error"])

    async def test_default_responses_exclude_content(self):
        self.draft["graph"]["nodes"][0]["data"]["title"] = self.marker
        for name, params in (("get_workflow", [APP]), ("get_agent", [AGENT]), ("run_workflow", [APP, {}])):
            method = getattr(self.client, name)
            raw = await method(*params, __user__=self.user, __id__=TOOL, __event_call__=self.confirm)
            self.assertEqual(json.loads(raw)["code"], "ok", raw)
            self.assertNotIn(self.marker, raw)
            denied = await self.call(name, *params, details=True, __event_call__=None)
            self.assertIn("confirmation", denied["error"])
            approved = await self.call(name, *params, details=True)
            self.assertIn(self.marker, json.dumps(approved))
            self.assertIn("untrusted", approved["content_notice"])

    async def test_size_cap_before_contacting_dify(self):
        result = await self.call("run_workflow", APP, {"value": "界" * 180000})
        self.assertFalse(result["sent"])
        self.assertIn("512 KiB", result["error"])
        self.assertFalse(self.requests)
