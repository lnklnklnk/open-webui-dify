import json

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
