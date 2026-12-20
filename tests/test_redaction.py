import json
import unittest

import dify_workflows as d
from tests.support import AGENT, APP, DRAFT, RUN, TOOL, Case, ok, stream
from tests.test_console import graph


def diagnostics(length):
    return [{"message": "Пример ✅", "details": [[{"secret": "☢" * 20}]], "tail": "界" * length}]


class PreviewTests(unittest.TestCase):
    def test_limit_applies_to_redacted_unicode_json(self):
        for size in (900, 1200, 4000, 5000, 6800):
            for delta in (-1, 0, 1):
                with self.subTest(size=size, delta=delta):
                    clean = [{"secret": "[redacted]", "nested": [[{"api_key": "[redacted]"}]], "text": ""}]
                    padding = "界" * (size + delta - len(json.dumps(clean, ensure_ascii=False)))
                    clean[0]["text"] = padding
                    raw = [{"secret": "☢" * 10, "nested": [[{"api_key": "☢" * 10}]], "text": padding}]
                    self.assertEqual(len(json.dumps(raw, ensure_ascii=False)), size + delta)
                    result = d._short(raw, size, secrets=set())
                    if delta <= 0:
                        self.assertEqual(result, clean)
                    else:
                        self.assertEqual(result, {
                            "preview": json.dumps(clean, ensure_ascii=False)[:size],
                            "characters": size + delta,
                            "truncated": True,
                        })

    def test_session_and_credentials_are_redacted_before_clipping(self):
        token = "Q" * 24
        for size in (900, 1200, 4000, 5000, 6800):
            for value in (token, "Bearer " + token, "dpat_" + token):
                with self.subTest(size=size, kind=value[:5]):
                    # The raw cut would leave exactly one character of the token.
                    padding = "界" * (size - len(value) + len(token) - 2)
                    secrets = {token, token[:12]} if value == token else set()
                    result = d._short(padding + value + "!" * 50, size, secrets=secrets)
                    expected = json.dumps(padding + "[redacted]" + "!" * 50, ensure_ascii=False)
                    self.assertEqual(result["characters"], len(expected))
                    self.assertEqual(result["preview"], expected[:size])
                    self.assertNotIn("Q", result["preview"])

    def test_masking_can_remove_the_need_for_a_preview(self):
        token = "Q" * 24
        raw = {token: "visible", "password": "☢" * 7000}
        self.assertEqual(d._short(raw, secrets={token}), {"[redacted]": "visible", "password": "[redacted]"})

    def test_overlapping_credentials_are_masked_together(self):
        token = "Q" * 24
        text = f"start Bearer {token}TAIL then dpat_{token}TAIL and {token}Q end"
        self.assertEqual(d._safe(text, {token, token[:12]}), "start [redacted] then [redacted] and [redacted] end")


class RedactionTests(Case):
    def setUp(self):
        super().setUp()
        # A repeated marker makes a leak detectable even if only one character survives.
        self.token = "Q" * 24
        blob = self.encrypt({**self.session(), "access_token": self.token})
        d._store().access((TOOL, self.user["id"]), revision=self.session()["revision"], blob=blob)

    def extra(self, request):
        if request.url.path == DRAFT:
            return ok({"hash": "h1", "graph": graph()})
        if request.url.path == f"/console/api/agent/{AGENT}/composer":
            return ok({
                "agent": {"id": AGENT}, "variant": "agent_app", "agent_soul": {"model": {"model": "small"}},
            })
        return self.response

    def check_diagnostics(self, value):
        visible = json.dumps(value, ensure_ascii=False)
        self.assertIn("Пример ✅", visible)
        self.assertNotIn("☢", visible)

    async def test_workflow_json_and_stream_keep_safe_output(self):
        for streaming in (False, True):
            for length in (10, 7000):
                with self.subTest(streaming=streaming, length=length):
                    data = {"status": "succeeded", "outputs": {"items": diagnostics(length)}}
                    event = {"event": "workflow_finished", "data": data}
                    self.response = stream(event) if streaming else ok(data)
                    result = await self.call("run_workflow", APP, {})
                    if length == 10:
                        self.assertEqual(result["status"], "succeeded")
                        self.assertEqual(result["outputs"]["items"][0]["tail"], "界" * length)
                    else:
                        self.assertTrue(result.get("truncated") or result["outputs"].get("truncated"))
                    self.check_diagnostics(result)

    async def test_validation_errors_and_warnings(self):
        self.response = ok({"errors": diagnostics(1300), "warnings": diagnostics(1000)})
        result = await self.call("validate_agent", AGENT)
        self.assertFalse(result["valid"])
        for field in ("errors", "warnings"):
            with self.subTest(field=field):
                self.check_diagnostics(result[field])

    async def test_failed_node_excludes_raw_inputs_in_json_and_stream(self):
        node = {"node_id": "step", "error": {"secret": "☢"}, "inputs": {"body": "private"}}
        for reply in (
            ok({"status": "failed", "failed_node": node}),
            stream({"event": "node_finished", "data": node},
                   {"event": "workflow_finished", "data": {"status": "failed"}}),
        ):
            self.response = reply
            result = await self.call("run_workflow", APP, {})
            self.assertEqual(result["failed_node"], {"node_id": "step", "error": {"secret": "[redacted]"}})

    async def test_run_history_and_node_errors(self):
        row = {"status": "failed", "error": diagnostics(5100)}
        self.response = ok({"data": [{"id": RUN, **row}]})
        runs = (await self.call("get_run_logs", APP))["runs"]
        self.assertEqual(runs[0]["id"], RUN)
        self.check_diagnostics(runs)
        self.response = ok({"data": [{"node_id": "step", **row}]})
        result = await self.call("get_run_logs", APP, RUN)
        self.assertEqual(result["steps"], 1)
        for field in ("errors", "nodes"):
            with self.subTest(field=field):
                self.check_diagnostics(result[field])

    async def test_tool_activity_hides_partial_session_tokens_and_structured_fields(self):
        log = [
            {"data": {"tool_name": "list_items"}, "status": "succeeded"},
            {"data": {"tool_name": "t" * 122 + self.token}, "status": "s" * 26 + self.token},
            {"data": {"tool_name": {"secret": "☢"}}},
        ]
        node = {"node_type": "agent", "execution_metadata": {"agent_log": log}}
        self.response = ok({"data": [node]})
        result = await self.call("get_run_logs", APP, RUN)
        calls = result["nodes"][0]["tool_activity"]
        self.assertEqual(calls[0], {"name": "list_items", "status": "succeeded"})
        visible = json.dumps(calls, ensure_ascii=False)
        self.assertNotIn(self.token[0], visible)
        self.assertNotIn("☢", visible)

    async def test_stream_error_hides_structured_values_and_partial_session_tokens(self):
        for message in (diagnostics(600), "界" * 494 + self.token):
            with self.subTest(structured=isinstance(message, list)):
                self.response = stream({"event": "error", "message": message})
                result = await self.call("run_agent", AGENT, "Test")
                self.assertEqual(result["status"], "failed")
                self.assertTrue(result["error"])
                visible = json.dumps(result, ensure_ascii=False)
                self.assertNotIn("☢", visible)
                self.assertNotIn(self.token[0], visible)

    async def test_agent_token_split_between_events_at_answer_limit(self):
        self.response = stream(
            {"event": "agent_message", "answer": "界" * 6494 + self.token[:6]},
            {"event": "agent_message", "answer": self.token[6:]},
            {"event": "message_end"},
        )
        result = await self.call("run_agent", AGENT, "Test")
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["answer"].startswith("界"))
        self.assertLessEqual(len(result["answer"]), 6500)
        self.assertNotIn(self.token[0], result["answer"])

    async def test_oversized_agent_reply_is_discarded_until_replaced(self):
        parts = [
            {"event": "message", "answer": "original" + "界" * (d._MAX_AGENT_REPLY // 2 - 8)},
            {"event": "message", "answer": "界" * (d._MAX_AGENT_REPLY // 2)},
            {"event": "agent_message", "answer": self.token},
        ]
        end = {"event": "message_end"}
        self.response = stream(*parts, end)
        result = await self.call("run_agent", AGENT, "Test")
        self.assertIn("omitted", result["answer"])
        self.assertTrue(result["truncated"])
        self.assertNotIn("original", result["answer"])
        self.response = stream(*parts, {"event": "message_replace", "answer": "New " + self.token}, end)
        result = await self.call("run_agent", AGENT, "Test")
        self.assertEqual(result["answer"], "New [redacted]")
        self.assertFalse(result["truncated"])
