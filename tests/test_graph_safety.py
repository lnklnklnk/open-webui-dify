import copy
import json
from unittest.mock import patch
from uuid import uuid4

import dify_workflows as d
from tests.support import AGENT, APP, DRAFT, INLINE, SNAPSHOT, ok
from tests.test_console import ConsoleFixture, graph


class GraphSafetyTests(ConsoleFixture):
    def load(self, value):
        self.draft = {"hash": "same-server-hash", "graph": value, "features": {}}
        return d._draft_hash(self.draft)

    async def test_summary_is_minimal_and_pagination_tracks_projected_data(self):
        value = graph()
        value["nodes"][0]["data"].update(title="private", description="private" * 1500)
        version = self.load(value)
        brief = await self.call("get_workflow", APP, details=False)
        self.assertNotIn("private", json.dumps(brief))
        self.assertEqual(brief["summary"]["nodes"][0], {"id": "entry", "type": "start"})
        self.assertFalse(self.prompts)
        single = await self.call("get_workflow", APP, node_id="out", draft_hash=version)
        self.assertEqual(single["node"], value["nodes"][1])
        first = await self.call("get_workflow", APP)
        self.assertEqual(first["next_offset"], 9000)
        self.assertIn("error", await self.call("get_workflow", APP, first["next_offset"]))
        second = await self.call("get_workflow", APP, first["next_offset"], version)
        self.assertEqual(json.loads(first["graph_json"] + second["graph_json"]), value)
        value["nodes"][0]["data"]["title"] = "new projection"
        conflict = await self.call("get_workflow", APP, first["next_offset"], version)
        self.assertIn("changed", conflict["error"])
        self.assertNotIn("graph_json", conflict)
        self.assertIn("changed", (await self.call("update_workflow", APP, graph(), version))["error"])
        self.assertFalse(self.generation)

    async def test_patch_preserves_unrelated_nodes_edges_and_nested_fields(self):
        value = graph()
        value["nodes"][0]["data"]["api_key"] = self.password
        value["nodes"][1]["data"]["settings"] = {"x": 1, "flags": [1, 2]}
        version = self.load(value)
        result = await self.call("patch_workflow", APP, "out", {"settings": {"flags": [3]}}, version)
        self.assertTrue(result["complete"], result)
        expected = copy.deepcopy(value)
        expected["nodes"][1]["data"]["settings"]["flags"] = [3]
        self.assertEqual(expected, self.draft["graph"])
        self.assertNotIn(self.password, json.dumps(self.prompts))

    async def test_masked_node_omission_is_blocked_even_before_confirmation(self):
        value = graph({"type": "http-request", "api_key": self.password})
        value["nodes"][-1]["data"]["outputs"] = []
        version = self.load(value)
        result = await self.call("update_workflow", APP, graph(), version)
        self.assertIn("masked", result["error"])
        self.assertFalse(self.generation)
        self.assertFalse(self.prompts)

    async def test_webhook_exemption_is_limited_to_dify_urls(self):
        value = graph(webhook=True)
        value["nodes"][0]["data"]["webhook_url"] = "https://dify.test/triggers/webhook/hook1"
        version = self.load(value)
        for changes in ({"api_key": "private"}, {"webhook_url": "https://example.test/other"}):
            result = await self.call("patch_workflow", APP, "entry", changes, version)
            self.assertIn("error", result)
        value["nodes"][0]["data"]["secret"] = "private"
        result = await self.call("patch_workflow", APP, "entry", {"title": "different"}, d._draft_hash(self.draft))
        self.assertIn("masked", result["error"])
        self.assertFalse(self.generation)

    async def test_diff_discloses_removed_nodes_routes_and_destinations_and_cancel_blocks_save(self):
        value = graph({"type": "http-request", "url": "https://example.test/hidden?name=private"})
        value["nodes"][-1]["data"]["outputs"] = []
        version = self.load(value)

        async def decline(event):
            self.prompts.append(event)
            return False

        result = await self.call("update_workflow", APP, graph(), version, __event_call__=decline)
        self.assertFalse(result["sent"])
        self.assertFalse(self.generation)
        message = self.prompts[-1]["data"]["message"]
        self.assertNotIn("private", message)
        diff = json.loads(message.split("```json\n")[1].split("\n```")[0])["action"]
        self.assertEqual(diff["nodes"]["removed"], ["analyst"])
        self.assertEqual(diff["edges"]["added"], ["entry-out"])
        self.assertEqual(diff["destinations"]["analyst"]["from"]["host"], "example.test")
        self.assertEqual(diff["routes"]["entry-out"]["to"]["target"], "out")

    async def test_configuration_change_during_confirmation_aborts(self):
        version = self.load(graph())

        async def approve(event):
            self.draft["features"] = {"changed": True}
            return True

        result = await self.call("patch_workflow", APP, "out", {"title": "Edit"}, version, __event_call__=approve)
        self.assertIn("changed", result["error"])
        self.assertFalse(self.generation)

    async def test_concurrent_settings_change_after_check_is_not_overwritten(self):
        version = self.load(graph())
        previous = self.extra

        def race(request):
            if request.url.path == DRAFT and request.method == "POST":
                self.draft.update(features={"changed": True}, conversation_variables=[{"id": "updated"}])
            return previous(request)

        with patch.object(self, "extra", side_effect=race):
            reply = await self.call("patch_workflow", APP, "out", {"title": "Edit"}, version)
        self.assertTrue(reply["complete"])
        self.assertEqual(self.draft["features"], {"changed": True})
        self.assertEqual(self.draft["conversation_variables"], [{"id": "updated"}])

    async def test_agent_source_revision_and_binding_must_be_explicit(self):
        node = (await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}"))["data"]
        self.state["agent_soul"]["prompt"]["system_prompt"] = "new instructions"
        reply = await self.call("update_workflow", APP, graph(node, webhook=True), "new")
        self.assertIn("source agent changed", reply["error"])
        node.pop("copy_from_agent_id")
        node.pop("copy_from_agent_hash")
        node["agent_binding"] = {"binding_type": "inline_agent", "agent_id": INLINE, "current_snapshot_id": SNAPSHOT}
        version = self.load(graph(copy.deepcopy(node), webhook=True))
        node["agent_binding"]["current_snapshot_id"] = str(uuid4())
        reply = await self.call("update_workflow", APP, graph(node, webhook=True), version)
        self.assertIn("bind_agent", reply["error"])
        self.assertFalse(self.generation)

    async def test_final_projected_snapshot_change_is_incomplete(self):
        node = (await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}"))["data"]
        previous = self.extra

        def race(request):
            response = previous(request)
            if request.url.path == DRAFT and request.method == "GET" and self.draft:
                value = response.json()
                nodes = value["graph"]["nodes"]
                if nodes[0]["data"].get("webhook_url"):
                    nodes[1]["data"]["agent_binding"]["current_snapshot_id"] = str(uuid4())
                    return ok(value)
            return response

        with patch.object(self, "extra", side_effect=race):
            reply = await self.call("update_workflow", APP, graph(node, webhook=True), "new")
        self.assertTrue(reply["saved"])
        self.assertFalse(reply["complete"])
        self.assertIn("analyst", reply["warning"])

    async def test_final_composer_must_prove_model_prompt_and_even_empty_tool_list(self):
        node = (await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}"))["data"]
        previous = self.extra
        for field, replacement in (
            ("model", {"model": "other"}),
            ("prompt", {"system_prompt": "changed"}),
            ("tools", {"dify_tools": [{"provider_type": "api", "tool_name": "unexpected"}]}),
            ("tools", None),
        ):
            with self.subTest(field=field, replacement=replacement):
                self.draft = None

                def race(request):
                    response = previous(request)
                    if request.url.path.endswith("/agent-composer") and request.method == "GET":
                        value = response.json()
                        value["agent_soul"][field] = replacement
                        return ok(value)
                    return response

                with patch.object(self, "extra", side_effect=race):
                    reply = await self.call("update_workflow", APP, graph(node, webhook=True), "new")
                self.assertTrue(reply["saved"])
                self.assertFalse(reply["complete"])
                self.assertEqual(reply["code"], "partial")

    async def test_unsupported_draft_is_read_only_even_when_replaced_with_simple_graph(self):
        value = graph({"type": "iteration"})
        version = self.load(value)
        self.assertEqual((await self.call("get_workflow", APP))["graph"], value)
        reply = await self.call("update_workflow", APP, graph(), version)
        self.assertFalse(reply["sent"])
        self.assertFalse(reply["saved"])

    async def test_structural_errors_are_local_and_report_field_paths(self):
        for selector in (["out", "text"], ["entry", 4], ["entry", "missing"], [[], "text"], None):
            with self.subTest(selector=selector):
                value = graph()
                value["nodes"][1]["data"]["outputs"] = [{"variable": "out", "value_selector": selector}]
                result = await self.call("validate_workflow", APP, value)
                self.assertFalse(result["structurally_valid"])
                self.assertFalse(result["run_supported"])
                self.assertIn("nodes[1].data.outputs[0].value_selector", result["issues"][0])
                self.assertIn("node_id=out", result["issues"][0])
        value = graph()
        value["nodes"][1]["data"]["outputs"] = None
        result = await self.call("update_workflow", APP, value, "new")
        self.assertIn("nodes[1].data.outputs", result["issues"][0])
        self.assertFalse(result["sent"])
        self.assertEqual(result["code"], "invalid_input")
        self.assertFalse(self.generation)

    async def test_unsupported_webhooks_and_nodes_are_not_runnable(self):
        value = graph(webhook=True)
        for change in ({"method": "GET"}, {"type": "unknown"}, {"content_type": "text/plain"}, {"status_code": 422}):
            with self.subTest(change=change):
                candidate = copy.deepcopy(value)
                candidate["nodes"][0]["data"].update(change)
                info = await self.call("validate_workflow", APP, candidate)
                self.assertFalse(info["valid"])
                self.assertFalse(info["editable"])
                self.assertFalse(info["run_supported"])
                if "type" not in change:
                    self.assertTrue(info["structurally_valid"])

    def test_selectors_cannot_reference_siblings_or_downstream_nodes(self):
        value = graph({"type": "llm", "prompt": "{{#other.text#}}"})
        value["nodes"].append({"id": "other", "data": {"type": "llm"}})
        value["edges"].append({"id": "side", "source": "entry", "target": "other"})
        self.assertIn("upstream", d._issues(value)[0])
        value["nodes"][1]["data"]["prompt"] = "{{#out.text#}}"
        self.assertIn("upstream", d._issues(value)[0])
        value["nodes"][1]["data"]["prompt"] = "Continue"
        self.assertEqual(d._issues(value), [])
