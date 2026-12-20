import json
from unittest.mock import patch

import dify_workflows as d
from tests.support import APP, APP_PATH, RUN, Case, ok


class RunLogTests(Case):
    def extra(self, request):
        self.assertEqual(request.method, "GET")
        self.assertEqual(request.url.path, APP_PATH + "/workflow-runs/" + RUN + "/node-executions")
        return ok({"data": [
            {"node_type": "trigger-webhook", "outputs": {
                "_webhook_raw": {"headers": {"secret": "hidden"}, "body": {"secret": "hidden"}},
                "ticket": "hidden", "access_token": "hidden",
            }},
            {"node_type": "agent", "execution_metadata": {"agent_log": [
                {"status": "succeeded", "data": {
                    "tool_name": "get_ticket", "tool_input": "hidden", "tool_output": "hidden",
                }},
                {"status": "succeeded", "data": {"content": "hidden"}},
            ]}},
        ]})

    async def test_run_trace_exposes_field_names_and_tool_status_only(self):
        logs = await self.call("get_run_logs", APP, RUN)
        self.assertEqual(logs["nodes"][0]["output_fields"], ["_webhook_raw.body", "ticket"])
        self.assertEqual(logs["nodes"][1]["tool_activity"], [{"name": "get_ticket", "status": "succeeded"}])
        self.assertNotIn("hidden", json.dumps(logs))

    async def test_details_hidden_unless_requested(self):
        logs = await self.call("get_run_logs", APP, RUN, details=False)
        self.assertNotIn("output_fields", logs["nodes"][0])
        self.assertNotIn("tool_activity", logs["nodes"][1])
        self.assertNotIn("ticket", json.dumps(logs))

    async def test_next_offset_and_limits_preserve_arrays_and_ids(self):
        rows = [{"node_id": f"node-{i}", "status": "succeeded"} for i in range(31)]
        rows[-1].update(node_type="trigger-webhook", outputs={f"field{i}": "hidden" for i in range(25)})
        with patch.object(self, "extra", side_effect=lambda r: ok({"data": rows})):
            first = await self.call("get_run_logs", APP, RUN)
            self.assertEqual(first["run_id"], RUN)
            self.assertEqual(first["next_offset"], 30)
            self.assertTrue(first["truncated"])
            second = await self.call("get_run_logs", APP, RUN, first["next_offset"])
            self.assertIsNone(second["next_offset"])
            node = second["nodes"][0]
            self.assertEqual(node["node_id"], "node-30")
            self.assertTrue(node["output_fields_truncated"])
            self.assertEqual(len(node["output_fields"]), 24)
            self.assertTrue(second["truncated"])
            self.assertNotIn("hidden", json.dumps(second))
            self.assertIn("error", await self.call("get_run_logs", APP, RUN, 31))

    async def test_long_errors_keep_structured_nodes_and_report_truncation(self):
        rows = [{"node_id": f"node-{i}", "error": "diagnostic" * 1000} for i in range(10)]
        with patch.object(self, "extra", side_effect=lambda r: ok({"data": rows})):
            logs = await self.call("get_run_logs", APP, RUN)
            self.assertTrue(logs["truncated"])
            self.assertTrue(logs["errors_truncated"])
            self.assertEqual(len(logs["errors"]), 5)
            self.assertNotIn("preview", logs["nodes"][0])
            self.assertLessEqual(len(logs["nodes"][0]["error"]), 500)
            minimal = await self.call("get_run_logs", APP, RUN, details=False)
            self.assertNotIn("diagnostic", json.dumps(minimal))
            self.assertTrue(minimal["nodes"][0]["has_error"])

    def test_persisted_agent_logs_report_actual_calls_without_exposing_arguments(self):
        row = d._trace_node({
            "node_type": "agent",
            "execution_metadata": {"agent_log": {
                "agent_tools": {"dify_tool_names": ["get_ticket", "list_tickets"]},
                "agent_backend": {"session_snapshot": "hidden"},
                "action_logs": [
                    {"status": "succeeded", "data": {
                        "tool_name": "get_ticket", "tool_input": "hidden", "tool_output": "hidden",
                    }},
                    {"status": "failed", "data": {"tool_name": "get_customer", "tool_output": "hidden"}},
                    {"status": "succeeded", "data": {"content": "hidden"}},
                ],
            }},
        })
        self.assertEqual(row["tool_activity"], [
            {"name": "get_ticket", "status": "succeeded"},
            {"name": "get_customer", "status": "failed"},
        ])
        self.assertNotIn("hidden", json.dumps(row))
        self.assertNotIn("list_tickets", json.dumps(row))

    def test_tool_activity_marks_truncation_only_after_twenty_named_calls(self):
        actions = [{"data": {"content": "hidden"}}]
        actions.extend({"data": {"tool_name": f"tool_{i}"}} for i in range(20))
        step = {"node_type": "agent", "execution_metadata": {"agent_log": {"action_logs": actions}}}
        row = d._trace_node(step)
        self.assertEqual(len(row["tool_activity"]), 20)
        self.assertNotIn("tool_activity_truncated", row)

        actions.append({"data": {"tool_name": "one_more"}})
        truncated = d._trace_node(step)
        self.assertTrue(truncated["tool_activity_truncated"])
        self.assertEqual(truncated["tool_activity"], row["tool_activity"])
