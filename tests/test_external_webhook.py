"""External delivery is performed by a separate sender, never by these methods."""

import json
from unittest.mock import patch
from uuid import uuid4

import httpx

import dify_workflows as d
from tests.support import APP, APP_PATH, DRAFT, ORIGIN, RUN, Case, ok, stream
from tests.test_console import graph


class ExternalWebhookTests(Case):
    def setUp(self):
        super().setUp()
        pending = patch.object(d, "_EXTERNAL_TESTS", {})
        pending.start()
        self.addCleanup(pending.stop)
        self.draft = {"graph": graph(webhook=True), "hash": "same"}
        self.hook = "hook-test"
        self.responses = []
        self.checked = 0

    def extra(self, req):
        path = req.url.path
        if path == DRAFT:
            return ok(self.draft)
        if path == APP_PATH + "/workflows/triggers/webhook":
            return ok({"node_id": "entry", "webhook_id": self.hook, "webhook_url": "https://other.invalid/live",
                       "webhook_debug_url": "https://other.invalid/fake"})
        if path == DRAFT + "/trigger/run":
            self.assertEqual(req.method, "POST")
            self.assertEqual(json.loads(req.content), {"node_id": "entry"})
            self.checked += 1
            reply = self.responses.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply
        if path == APP_PATH + "/workflow-runs/" + RUN:
            return ok({"status": "succeeded", "id": RUN, "outputs": {"text": "finished"}})
        raise AssertionError("Unexpected call: " + path)

    async def start(self):
        self.responses.append(ok({"status": "waiting", "retry_in": 750}))
        result = await self.call("start_workflow_test", APP)
        self.assertEqual(result["code"], "ok", result)
        self.assertEqual(result["status"], "waiting")
        self.assertEqual(result["test_url"], ORIGIN + "/triggers/webhook-debug/hook-test")
        self.assertNotIn("other.invalid", str(result))
        self.assertEqual(result["retry_after_ms"], 750)
        self.assertTrue(0 < result["expires_in"] <= 120)
        self.assertIn("debug URL", self.prompts[-1]["data"]["message"])
        return result["test_id"]

    async def poll(self, key, **options):
        return await self.call("check_workflow_test", APP, key, **options)

    async def test_wait_then_receive_one_external_event_and_close(self):
        key = await self.start()
        self.responses.extend([ok({"status": "waiting"}), stream(
            {"event": "workflow_started", "data": {"id": RUN}},
            {"event": "workflow_finished", "data": {"status": "succeeded", "total_tokens": 88,
                                                     "outputs": {"text": "done"}}},
        )])
        waiting = await self.poll(key, details=False)
        self.assertEqual(waiting["status"], "waiting")
        self.assertEqual(waiting["test_id"], key)
        self.assertNotIn("test_url", waiting)
        result = await self.poll(key)
        self.assertEqual((result["status"], result["run_id"]), ("succeeded", RUN))
        self.assertEqual(result["outputs"], {"text": "done"})
        self.assertIn("error", await self.poll(key))
        self.assertEqual(self.checked, 3)
        self.assertFalse(any(r.url.path.startswith("/triggers/webhook") for r in self.requests))

    async def test_one_run_by_id_only_after_running(self):
        key = await self.start()
        self.responses.append(ok({"status": "running", "workflow_run_id": RUN}))
        running = await self.poll(key, details=False)
        self.assertEqual(running["run_id"], RUN)
        self.assertEqual(running["next_read"], "check_workflow_test")
        result = await self.poll(key, details=False)
        self.assertEqual(result["status"], "succeeded")
        self.assertNotIn("outputs", result)
        self.assertEqual(self.checked, 2)
        self.assertEqual(self.requests[-1].method, "GET")
        self.assertTrue(self.requests[-1].url.path.endswith("/" + RUN))

    async def test_no_consent_or_invalid_trigger_cannot_arm(self):
        self.assertFalse((await self.call("start_workflow_test", APP, __event_call__=None))["sent"])
        self.hook = "hook?redirect=unsafe"
        bad = await self.call("start_workflow_test", APP)
        self.assertNotIn("test_url", bad)
        self.draft["graph"] = graph()
        self.assertFalse((await self.call("start_workflow_test", APP))["sent"])
        self.assertEqual(self.checked, 0)

    async def test_stale_event_cannot_expose_payload_or_open_listener(self):
        self.responses.append(ok({"status": "succeeded", "run_id": RUN, "outputs": {"text": "private-data"}}))
        reply = await self.call("start_workflow_test", APP)
        self.assertTrue(reply["previous_event"])
        self.assertNotIn("test_url", reply)
        self.assertNotIn("private-data", str(reply))
        self.assertNotIn("test_id", reply)
        self.assertFalse(d._EXTERNAL_TESTS)

    async def test_reservation_blocks_other_users_scripts_and_wrong_id(self):
        key = await self.start()
        self.save("second", "two")
        self.assertIn("error", await self.poll(key, user={"id": "second"}))
        self.assertIn("error", await self.poll(str(uuid4())))
        self.assertIn("error", await self.call("run_workflow", APP, {}))
        self.assertIn("error", await self.call("start_workflow_test", APP))
        self.assertEqual(self.checked, 1)
        self.assertFalse(any(r.url.path.startswith("/triggers/webhook") for r in self.requests))

    async def test_revision_and_hook_are_pinned_to_consent(self):
        key = await self.start()
        self.draft["hash"] = "changed"
        self.assertIn("error", await self.poll(key))
        self.draft["hash"] = "same"
        self.hook = "different"
        self.assertIn("error", await self.poll(key))
        self.hook = "hook-test"
        self.save("person-a", "new-session")
        self.assertIn("error", await self.poll(key))
        self.assertEqual(self.checked, 1)

    async def test_expired_test_fails_closed(self):
        key = await self.start()
        next(iter(d._EXTERNAL_TESTS.values()))["deadline"] = 0
        self.assertIn("error", await self.poll(key))
        self.assertEqual(self.checked, 1)

    async def test_ambiguous_network_result_never_repolls(self):
        key = await self.start()
        self.responses.append(httpx.ReadTimeout("hidden"))
        reply = await self.poll(key, details=False)
        self.assertEqual(reply["code"], "unknown")
        self.assertEqual(reply["next_read"], "get_run_logs")
        self.assertIn("error", await self.poll(key))
        self.assertEqual(self.checked, 2)

    async def test_unidentified_running_event_stops_without_another_poll(self):
        key = await self.start()
        self.responses.append(ok({"status": "running"}))
        reply = await self.poll(key, details=False)
        self.assertEqual(reply["code"], "unknown")
        self.assertEqual(reply["next_read"], "get_run_logs")
        self.assertIn("error", await self.poll(key))
        self.assertEqual(self.checked, 2)

    async def test_start_replacing_listener_does_not_execute_either_graph(self):
        key = await self.start()
        self.draft["graph"] = graph()
        self.assertIn("error", await self.poll(key, details=False))
        self.assertEqual(self.checked, 1)
        self.assertFalse(any(r.url.path.endswith("/draft/run") for r in self.requests))
