import copy
import json
from unittest.mock import patch

import httpx

import dify_workflows as d
from tests.support import AGENT, APP, APP_PATH, DRAFT, INLINE, PROVIDER, RUN, SNAPSHOT, Case, ok, stream


def graph(agent=None, webhook=False):
    first = {"id": "entry", "data": {"type": "trigger-webhook" if webhook else "start"}}
    last = {"id": "out", "data": {"type": "end", "outputs": []}}
    nodes = [first]
    if agent:
        nodes.append({"id": "analyst", "data": agent})
        last["data"]["outputs"] = [{"variable": "answer", "value_selector": ["analyst", "text"]}]
    nodes.append(last)
    return {
        "nodes": nodes,
        "edges": [
            {"id": a["id"] + "-" + b["id"], "source": a["id"], "target": b["id"]}
            for a, b in zip(nodes, nodes[1:])
        ],
    }


class ConsoleFixture(Case):
    def setUp(self):
        super().setUp()
        self.draft = None
        self.generation = 0
        self.state = {
            "agent": {"id": AGENT, "name": "Assistant"},
            "variant": "agent_app",
            "agent_soul": {
                "prompt": {"system_prompt": "Describe the event."},
                "model": {"model_provider": PROVIDER, "model": "small", "plugin_id": "vendor/plugin"},
                "tools": {},
                "knowledge": {},
                "config_files": [],
            },
            "active_config_is_published": False,
        }
        self.events = []
        self.pending = False
        self.inline = None
        self.debug_calls = 0

    def extra(self, request):
        path, method = request.url.path, request.method
        data = json.loads(request.content) if request.content else None
        if path == "/console/api/workspaces/current/models/model-types/llm":
            return ok(
                {
                    "data": [
                        {
                            "provider": PROVIDER,
                            "models": [
                                {"model": "small", "status": "active"},
                                {"model": "other", "status": "disabled"},
                            ],
                        }
                    ]
                }
            )
        if path == "/console/api/apps":
            if method == "POST":
                self.assertEqual(data["mode"], "workflow")
                return ok({"id": APP}, 201)
            self.assertEqual(request.url.params["mode"], "workflow")
            return ok({"data": [{"id": APP, "mode": "workflow", "name": "Test"}]})
        if path == "/console/api/agent":
            if method == "POST":
                return ok({"id": AGENT}, 201)
            return ok({"data": [self.state["agent"]]})
        if path == "/console/api/agent/" + AGENT + "/composer":
            if method == "PUT":
                self.assertEqual(data["save_strategy"], "save_to_current_version")
                self.assertNotIn("config_files", data["agent_soul"])
                self.state["agent_soul"] = data["agent_soul"]
            return ok(self.state)
        if path.endswith("/composer/validate"):
            return ok({"result": "success", "errors": [], "warnings": []})
        if path.endswith("/chat-messages"):
            return stream({"event": "agent_message", "answer": "Hi"}, {"event": "message_end"})
        if path == DRAFT:
            if method == "POST":
                self.assertEqual(data["hash"], self.draft and self.draft["hash"])
                self.assertNotIn("environment_variables", data)
                self.assertNotIn("environment_variable_patch", data)
                self.generation += 1
                if self.draft is None:
                    self.assertNotIn("_is_collaborative", data)
                    self.draft = {"features": data["features"], "conversation_variables": []}
                else:
                    self.assertTrue(data["_is_collaborative"])
                    self.assertEqual(data["features"], {})
                    self.assertNotIn("conversation_variables", data)
                self.draft.update(graph=data["graph"], hash=f"h{self.generation}")
                return ok({"result": "success", "hash": self.draft["hash"]})
            return ok(self.draft) if self.draft else ok({"code": "draft_workflow_not_exist"}, 404)
        if path == DRAFT + "/nodes/analyst/agent-composer":
            if method == "PUT":
                self.assertEqual(data["variant"], "workflow")
                self.assertEqual(data["save_strategy"], "node_job_only")
                self.assertEqual(data["node_job"]["workflow_prompt"], "Review {{#entry._webhook_raw#}}")
                self.assertEqual(
                    data["node_job"]["previous_node_output_refs"][0]["selector"], ["entry", "_webhook_raw"]
                )
                self.inline = data["agent_soul"]
            else:
                self.assertEqual(method, "GET")
            return ok(
                {
                    "agent_soul": self.inline,
                    "binding": {
                        "binding_type": "inline_agent",
                        "agent_id": INLINE,
                        "current_snapshot_id": SNAPSHOT,
                    }
                }
            )
        if path == APP_PATH + "/workflows/triggers/webhook":
            self.assertEqual(request.url.params["node_id"], "entry")
            return ok(
                {
                    "node_id": "entry",
                    "webhook_url": "https://dify.test/triggers/webhook/hook1",
                    "webhook_debug_url": "https://untrusted.test/triggers/webhook-debug/hook1",
                    "webhook_id": "hook1",
                }
            )
        if path == "/triggers/webhook-debug/hook1":
            self.assertTrue(self.pending)
            self.assertNotIn("cookie", request.headers)
            self.assertNotIn("x-csrf-token", request.headers)
            self.events.append(data)
            return ok({"ok": True})
        if path == DRAFT + "/trigger/run":
            self.debug_calls += 1
            if not self.events:
                self.pending = True
                return ok({"status": "waiting"})
        if path in (DRAFT + "/run", DRAFT + "/trigger/run"):
            return stream(
                {"event": "workflow_started", "workflow_run_id": RUN},
                {"event": "node_started", "data": {"internal": "hidden"}},
                {"event": "workflow_finished", "data": {"status": "succeeded", "outputs": {"text": "OK"}}},
            )
        if path == APP_PATH + "/workflow-runs":
            self.assertEqual(request.url.params["triggered_from"], "debugging")
            return ok({"data": [{"id": RUN, "status": "succeeded"}]})
        if path == APP_PATH + "/workflow-runs/" + RUN + "/node-executions":
            return ok({"data": [{"node_id": "out", "status": "succeeded", "inputs": "hidden"}]})
        return super().extra(request)


class ConsoleTests(ConsoleFixture):
    async def test_complete_roster_copy_and_webhook_debug(self):
        model = (await self.call("list_models"))["models"]
        self.assertEqual(model, [{"name": "small", "provider": PROVIDER, "mode": "chat"}])
        created = await self.call("create_agent", "Assistant")
        self.assertEqual(created["agent_id"], AGENT)
        self.assertEqual((await self.call("list_agents"))["agents"][0]["id"], AGENT)
        self.assertTrue((await self.call("validate_agent", AGENT, "Summarize."))["valid"])
        changed = await self.call(
            "update_agent", AGENT, created["draft_hash"], "Summarize.", PROVIDER, "small"
        )
        self.assertTrue(changed["saved"])
        self.assertEqual((await self.call("get_agent", AGENT))["system_prompt"], "Summarize.")
        self.assertEqual((await self.call("run_agent", AGENT, "Hi"))["answer"], "Hi")
        node = await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}")
        self.assertEqual((await self.call("create_workflow", "Events"))["app_id"], APP)
        self.assertEqual((await self.call("list_workflows"))["workflows"][0]["id"], APP)
        initial = await self.call("get_workflow", APP)
        self.assertEqual(initial["draft_hash"], "new")
        requested = graph(node["data"], webhook=True)
        self.assertTrue((await self.call("validate_workflow", APP, requested))["valid"])
        self.assertIsNone(self.draft)
        result = await self.call("update_workflow", APP, requested, "new")
        self.assertTrue(result["complete"], result)
        self.assertEqual(self.inline["prompt"]["system_prompt"], "Summarize.")
        entry, middle, _ = self.draft["graph"]["nodes"]
        self.assertEqual(entry["data"]["variables"][0]["variable"], "_webhook_raw")
        self.assertEqual(middle["data"]["agent_binding"]["current_snapshot_id"], SNAPSHOT)
        self.assertNotIn("copy_from_agent_id", middle["data"])
        fresh = await self.call("get_workflow", APP)
        self.assertNotIn("/triggers/webhook/", json.dumps(fresh))
        test = await self.call("run_workflow", APP, {"issue": "example"})
        self.assertEqual(test["outputs"], {"text": "OK"})
        self.assertEqual(test["run_id"], RUN)
        self.assertEqual(self.events, [{"issue": "example"}])
        self.assertEqual(self.debug_calls, 2)
        self.assertEqual((await self.call("get_run_logs", APP))["runs"][0]["id"], RUN)
        logs = await self.call("get_run_logs", APP, RUN)
        self.assertEqual(logs["steps"], 1)
        self.assertNotIn("hidden", json.dumps(logs))
        self.assertIn(
            "published",
            (await self.call("bind_agent", APP, AGENT, "analyst", "Review", result["draft_hash"]))["error"],
        )
        self.state["active_config_is_published"] = True
        linked = await self.call("bind_agent", APP, AGENT, "analyst", "Review", result["draft_hash"])
        self.assertTrue(linked["saved"])
        self.assertEqual(self.draft["graph"]["nodes"][1]["data"]["agent_binding"]["agent_id"], AGENT)
        for r in self.requests:
            self.assertNotIn("/openapi/", r.url.path)
            self.assertNotIn("publish", r.url.path)
            self.assertNotIn("/triggers/webhook/", r.url.path)
            self.assertNotIn("authorization", r.headers)
            self.assertNotEqual(r.method, "DELETE")

    async def test_copy_edit_keeps_requested_task_when_dify_projects_old_job(self):
        # A second inline copy at the same node is a two-stage edit. After the
        # graph POST, Dify projects the prior job until the composer PUT commits.
        original = self.extra
        previous = "Describe the event."
        requested = "Review {{#entry._webhook_raw.body#}}"
        binding = {"binding_type": "inline_agent", "agent_id": INLINE, "current_snapshot_id": SNAPSHOT}
        prior = (await self.call("get_agent_node", AGENT, previous))["data"]
        prior.pop("copy_from_agent_id")
        prior.pop("copy_from_agent_hash")
        prior["agent_binding"] = binding
        self.draft = {"graph": graph(prior, webhook=True), "features": {}, "hash": "old"}
        new_node = (await self.call("get_agent_node", AGENT, requested))["data"]
        jobs = []

        def overlay(request):
            if request.url.path == DRAFT and request.method == "GET":
                view = copy.deepcopy(self.draft)
                data = view["graph"]["nodes"][1]["data"]
                data.update(
                    agent_binding=binding, agent_task=jobs[-1]["workflow_prompt"] if jobs else previous
                )
                return ok(view)
            if request.url.path == DRAFT + "/nodes/analyst/agent-composer":
                if request.method == "PUT":
                    body = json.loads(request.content)
                    jobs.append(body["node_job"])
                    self.inline = body["agent_soul"]
                return ok({"binding": binding, "agent_soul": self.inline})
            return original(request)

        with patch.object(self, "extra", side_effect=overlay):
            version = (await self.call("get_workflow", APP))["draft_hash"]
            result = await self.call("update_workflow", APP, graph(new_node, webhook=True), version)
            fresh = await self.call("get_workflow", APP)
        self.assertTrue(result["complete"], result)
        self.assertEqual(jobs[0]["workflow_prompt"], requested)
        self.assertEqual(
            jobs[0]["previous_node_output_refs"][0]["selector"], ["entry", "_webhook_raw", "body"]
        )
        self.assertEqual(fresh["graph"]["nodes"][1]["data"]["agent_task"], requested)

    async def test_final_readback_cannot_report_success_for_stale_task(self):
        node = (await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}"))["data"]
        original = self.extra

        def stale(request):
            answer = original(request)
            if request.url.path == DRAFT and request.method == "GET" and self.draft:
                view = answer.json()
                if view["graph"]["nodes"][0]["data"].get("webhook_url"):
                    view["graph"]["nodes"][1]["data"]["agent_task"] = "Out of date"
                    return ok(view)
            return answer

        with patch.object(self, "extra", side_effect=stale):
            result = await self.call("update_workflow", APP, graph(node, webhook=True), "new")
        self.assertTrue(result["saved"])
        self.assertFalse(result["complete"])
        self.assertIn("analyst", result["warning"])

    async def test_saved_settings_survive_graph_edits(self):
        await self.call("update_workflow", APP, graph(), "new")
        self.draft.update(
            features={"file_upload": {"enabled": False}}, conversation_variables=[{"id": "one"}]
        )
        original = copy.deepcopy(self.draft)
        change = graph()
        change["nodes"][0]["data"]["title"] = "Read"
        stale = await self.call("update_workflow", APP, change, "old")
        self.assertIn("changed", stale["error"])
        self.assertEqual(self.draft, original)
        result = await self.call("update_workflow", APP, change, d._draft_hash(self.draft))
        self.assertTrue(result["saved"])
        self.assertEqual(self.draft["features"], original["features"])
        self.assertEqual(self.draft["conversation_variables"], original["conversation_variables"])
        self.assertEqual((await self.call("run_workflow", APP, {}))["status"], "succeeded")
        self.assertEqual(self.debug_calls, 0)

    async def test_bad_graph_does_not_save(self):
        bad = graph()
        bad["edges"][0]["target"] = "missing"
        self.assertFalse((await self.call("update_workflow", APP, bad, "new"))["saved"])
        self.assertIsNone(self.draft)
        cycle = graph()
        cycle["edges"].append({"id": "cycle", "source": "out", "target": "entry"})
        self.assertFalse((await self.call("validate_workflow", APP, cycle))["valid"])
        self.assertFalse((await self.call("validate_workflow", APP, graph({"type": "start"})))["valid"])

    async def test_do_not_guess_on_unrecognized_404(self):
        with patch.object(self, "extra", return_value=ok({"code": "not_found"}, 404)):
            result = await self.call("update_workflow", APP, graph(), "new")
            self.assertIn("404", result["error"])
            self.assertFalse(any(r.method == "POST" for r in self.requests))

    async def test_secret_values_do_not_reach_model(self):
        await self.call("update_workflow", APP, graph(), "new")
        node = self.draft["graph"]["nodes"][0]
        node["data"]["api_key"] = self.password
        result = await self.call("get_workflow", APP)
        self.assertEqual(result["graph"]["nodes"][0]["data"]["api_key"], d._REDACTED)
        result["graph"]["nodes"][0]["data"]["title"] = "Change"
        reply = await self.call("update_workflow", APP, result["graph"], result["draft_hash"])
        self.assertIn("masked", reply["error"])
        self.assertEqual(self.generation, 1)

    async def test_agent_edit_conflicts_and_resources(self):
        response = await self.call("update_agent", AGENT, "stale", "New")
        self.assertIn("changed", response["error"])
        self.state["agent_soul"]["tools"] = {"configured": [{"id": "x"}]}
        self.assertIn("error", await self.call("get_agent_node", AGENT, "Run"))
        self.assertTrue(all(r.method == "GET" for r in self.requests))

    async def test_no_agent_preview_fallback(self):
        original = self.extra

        def handler(request):
            if request.url.path.endswith("/chat-messages"):
                return ok({"code": "agent_preview_unavailable"}, 403)
            return original(request)

        with patch.object(self, "extra", side_effect=handler):
            reply = await self.call("run_agent", AGENT, "Test")
            self.assertIn("Preview is unavailable", reply["error"])
            self.assertEqual(len([r for r in self.requests if r.method == "POST"]), 1)

    async def test_incomplete_stream_is_not_a_success(self):
        await self.call("update_workflow", APP, graph(), "new")
        old = self.extra

        def handler(request):
            if request.url.path.endswith("/run"):
                return stream({"event": "workflow_started", "workflow_run_id": RUN})
            return old(request)

        with patch.object(self, "extra", side_effect=handler):
            result = await self.call("run_workflow", APP, {})
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["run_id"], RUN)

    async def test_no_duplicate_write_after_timeout(self):
        with patch.object(self, "extra", side_effect=httpx.ReadTimeout("timeout")) as send:
            result = await self.call("create_workflow", "demo")
        self.assertIn("history", result["error"])
        self.assertEqual(send.call_count, 1)

    async def test_partial_inline_setup_does_not_claim_success(self):
        node = await self.call("get_agent_node", AGENT, "Review {{#entry._webhook_raw#}}")
        original = self.extra

        def handler(request):
            if request.url.path.endswith("/agent-composer"):
                return ok({"code": "denied"}, 403)
            return original(request)

        with patch.object(self, "extra", side_effect=handler):
            result = await self.call("update_workflow", APP, graph(node["data"], webhook=True), "new")
        self.assertEqual(self.generation, 1)
        self.assertTrue(result["saved"])
        self.assertFalse(result["complete"])

    async def test_refuse_new_webhook_event_when_listener_is_busy(self):
        result = await self.call("update_workflow", APP, graph(webhook=True), "new")
        self.assertTrue(result["complete"])
        self.events = [{"previous": True}]
        reply = await self.call("run_workflow", APP, {"new": True})
        self.assertEqual(reply["status"], "unknown")
        self.assertEqual(reply["run_id"], RUN)
        self.assertTrue(reply["previous_event"])
        self.assertEqual(reply["delivery"], "not_sent")
        self.assertEqual(reply["observed_status"], "succeeded")
        self.assertNotIn("outputs", reply)
        self.assertEqual(self.events, [{"previous": True}])

    async def test_stale_draft_rejected_by_server_after_initial_check(self):
        await self.call("update_workflow", APP, graph(), "new")
        original = self.extra

        def handler(request):
            if request.url.path == DRAFT and request.method == "POST":
                return ok({"code": "draft_workflow_not_sync"}, 409)
            return original(request)

        with patch.object(self, "extra", side_effect=handler):
            reply = await self.call("update_workflow", APP, graph(), d._draft_hash(self.draft))
        self.assertIn("changed", reply["error"])
        self.assertEqual(self.generation, 1)
