import json
from unittest.mock import patch
from uuid import uuid4

import httpx

import configure
import dify_workflows as d
from tests.support import APP, APP_PATH, ORIGIN, RUN, WORKSPACE, Case, ok

SIM = "https://sim.test"
ENDPOINTS = [SIM + "/assets/{hostname}"]


class MockSocTests(Case):
    def setUp(self):
        super().setUp()
        site = patch.object(d, "_SITE", {"mock_soc_origin": SIM, "api_endpoints": ENDPOINTS})
        site.start()
        self.addCleanup(site.stop)
        self.sent = []
        self.failure = None

    def route(self, request):
        if request.url.host != "sim.test":
            return super().route(request)
        self.assertEqual(str(request.url), SIM + "/api/events/send")
        self.assertEqual(request.method, "POST")
        self.assertFalse({"authorization", "cookie", "x-csrf-token"} & set(request.headers))
        body = json.loads(request.content)
        self.assertEqual(set(body), {"scenario_id", "alert_type", "target"})
        self.assertEqual(body["target"], "local")
        self.sent.append(body)
        if self.failure is not None:
            return self.failure
        alert = {"id": str(uuid4()), "agent": {"name": body["scenario_id"]}, "data": {}}
        if body["alert_type"] == "file_activity":
            alert["data"]["evidence_id"] = str(uuid4())
        else:
            alert["syscheck"] = {"event": "modified"}
        return ok({
            "alert": alert,
            "delivery": {"target": "local", "status_code": 200, "received_id": alert["id"]},
            "expected_result": "reference result",
        })

    async def generate(self, host, kind):
        return json.loads(await self.client._invoke(
            self.user, "dify_workflows", d.Console.generate_mock_alert, host, kind
        ))

    def test_feature_is_opt_in_and_origin_is_fixed(self):
        self.assertFalse(hasattr(d.Tools, "generate_mock_alert"))
        for origin in (SIM + "/extra", "https://another.test", SIM + "?key=secret"):
            with self.assertRaises(ValueError):
                configure.render(ORIGIN, WORKSPACE, "", ENDPOINTS, origin)
        source = configure.render(ORIGIN, WORKSPACE, "", ENDPOINTS, SIM)
        namespace = {"__name__": "tool_test"}
        exec(compile(source, "dify_workflows.py", "exec"), namespace)
        self.assertTrue(hasattr(namespace["Tools"], "generate_mock_alert"))

    async def test_only_event_is_returned_and_no_dify_run_occurs(self):
        single = await self.generate("WS-01", "file_integrity")
        batch = await self.generate("DC-01", "file_activity")
        self.assertIn("syscheck", single)
        self.assertIn("evidence_id", batch["data"])
        self.assertNotEqual(single["id"], batch["id"])
        for event in (single, batch):
            self.assertNotIn("expected_result", event)
            self.assertNotIn("delivery", event)
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(any("workflow" in r.url.path for r in self.requests))

    async def test_invalid_scenarios_do_not_contact_simulator(self):
        for host, kind in [("WS-01", "other"), ("unknown", "file_activity")]:
            self.assertIn("error", await self.generate(host, kind))
        with patch.object(d, "_SITE", {}):
            self.assertIn("error", await self.generate("DC-01", "file_activity"))
        self.assertFalse(self.sent)

    async def test_no_redirect_or_retry_and_bad_receipt_is_rejected(self):
        for index, response in enumerate([
            httpx.Response(302, headers={"Location": "https://elsewhere.test"}),
            httpx.Response(200, content=b" " * 65537),
            ok({"delivery": {"target": "webhook"}, "alert": {}}),
            ok({"delivery": {"target": "local", "status_code": 200, "received_id": str(uuid4())},
                "alert": {"id": str(uuid4())}}),
        ], 1):
            self.failure = response
            self.assertIn("error", await self.generate("DC-01", "file_activity"))
            self.assertEqual(len(self.sent), index)

    def extra(self, request):
        self.assertEqual(request.url.path, APP_PATH + "/workflow-runs/" + RUN + "/node-executions")
        return ok({"data": [
            {"node_type": "trigger-webhook", "outputs": {
                "_webhook_raw": {"headers": {"secret": "hidden"}, "body": {"secret": "hidden"}},
                "alert": "hidden", "access_token": "hidden",
            }},
            {"node_type": "agent", "execution_metadata": {"agent_log": [
                {"status": "succeeded", "data": {
                    "tool_name": "get_host", "tool_input": "hidden", "tool_output": "hidden",
                }},
                {"status": "succeeded", "data": {"content": "hidden"}},
            ]}},
        ]})

    async def test_run_trace_exposes_field_names_and_tool_status_only(self):
        logs = await self.call("get_run_logs", APP, RUN)
        self.assertEqual(logs["nodes"][0]["output_fields"], ["_webhook_raw.body", "alert"])
        self.assertEqual(logs["nodes"][1]["tool_activity"], [{"name": "get_host", "status": "succeeded"}])
        self.assertNotIn("hidden", json.dumps(logs))

    def test_persisted_agent_logs_report_actual_calls_without_exposing_arguments(self):
        row = d._trace_node({
            "node_type": "agent",
            "execution_metadata": {"agent_log": {
                "agent_tools": {"dify_tool_names": ["host", "archive"]},
                "agent_backend": {"session_snapshot": "hidden"},
                "action_logs": [
                    {"status": "succeeded", "data": {
                        "tool_name": "host", "tool_input": "hidden", "tool_output": "hidden",
                    }},
                    {"status": "failed", "data": {"tool_name": "shell_run", "tool_output": "hidden"}},
                    {"status": "succeeded", "data": {"content": "hidden"}},
                ],
            }},
        })
        self.assertEqual(row["tool_activity"], [
            {"name": "host", "status": "succeeded"},
            {"name": "shell_run", "status": "failed"},
        ])
        self.assertNotIn("hidden", json.dumps(row))
        self.assertNotIn("archive", json.dumps(row))
