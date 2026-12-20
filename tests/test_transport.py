import asyncio
import json
from unittest.mock import patch

import httpx

import dify_workflows as d
from tests.support import AGENT, APP, APP_PATH, DRAFT, RUN, Case, ok, stream
from tests.test_console import graph


class Fragments(httpx.AsyncByteStream):
    def __init__(self, *items):
        self.items = items
        self.closed = False
        self.read = 0

    async def __aiter__(self):
        for item in self.items:
            self.read += 1
            if isinstance(item, Exception):
                raise item
            if isinstance(item, asyncio.Event):
                item.set()
                await asyncio.Future()
            yield item

    async def aclose(self):
        self.closed = True


def sse(*items):
    return httpx.Response(200, stream=Fragments(*items), headers={"content-type": "text/event-stream"})


class TransportTests(Case):
    def setUp(self):
        super().setUp()
        self.graph = graph()
        self.response = None
        self.polls = []
        self.deliveries = 0
        self.delivery_status = 200

    def extra(self, request):
        path = request.url.path
        if path == DRAFT:
            return ok({"graph": self.graph, "hash": "1"})
        if path.endswith("/composer"):
            return ok({"agent": {"id": AGENT}, "variant": "agent_app", "agent_soul": {}})
        if path == APP_PATH + "/workflows/triggers/webhook":
            return ok({"node_id": "entry", "webhook_url": "hidden", "webhook_id": "hook"})
        if path == DRAFT + "/trigger/run":
            return self.polls.pop(0)
        if path == "/triggers/webhook-debug/hook":
            self.deliveries += 1
            return ok({"response": "hidden"}, self.delivery_status)
        return self.response

    async def test_malformed_stream_timeout_and_early_eof_preserve_run_id(self):
        started = stream({"event": "workflow_started", "data": {"id": RUN}}).content
        for tail in (b"data: {private}\n", httpx.ReadTimeout("private"), TimeoutError(), b""):
            with self.subTest(tail=tail):
                self.response = sse(started[:7], started[7:], tail)
                result = await self.call("run_workflow", APP, {})
                self.assertEqual(result["status"], "unknown")
                self.assertTrue(result["sent"])
                self.assertFalse(result["verified"])
                self.assertTrue(result["truncated"])
                self.assertEqual(result["run_id"], RUN)
                self.assertEqual(result["next_read"], "get_run_logs")
                self.assertNotIn("private", json.dumps(result))
                self.assertTrue(self.response.is_closed)
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 4)

    async def test_stream_line_event_and_byte_budgets_stop_reading(self):
        started = stream({"event": "workflow_started", "workflow_run_id": RUN}).content
        cases = [
            ("_MAX_LINE", 256, [b"data: " + b"a" * 250, b"b"]),
            ("_MAX_EVENTS", 2, [b": ping\n: ping\n"]),
            ("_MAX_STREAM", len(started) + 32, [b"\n" * 33]),
        ]
        for key, limit, tail in cases:
            with self.subTest(limit=key), patch.object(d, key, limit):
                body = Fragments(started, *tail, b"never read")
                self.response = httpx.Response(200, stream=body, headers={"content-type": "text/event-stream"})
                result = await self.call("run_workflow", APP, {})
                self.assertEqual(result["run_id"], RUN)
                self.assertEqual(result["status"], "unknown")
                self.assertTrue(body.closed)
                self.assertLess(body.read, len(body.items))

    async def test_agent_has_distinct_status_and_truncation_flags(self):
        self.response = stream({"event": "agent_message", "answer": "x" * 8000, "conversation_id": AGENT},
                               {"event": "message_end", "message_id": RUN})
        result = await self.call("run_agent", AGENT, "preview")
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["answer"]), 6500)
        self.assertEqual(result["conversation_id"], AGENT)
        self.assertEqual(result["message_id"], RUN)
        self.assertIn("next_read", result)
        self.response = sse(stream({"event": "message", "message_id": RUN, "answer": "hidden"}).content,
                            httpx.ReadError("hidden"))
        result = await self.call("run_agent", AGENT, "preview")
        self.assertEqual(result["message_id"], RUN)
        self.assertEqual(result["status"], "unknown")
        self.assertNotIn("hidden", json.dumps(result))

    async def test_limits_apply_to_success_error_and_compressed_responses(self):
        for status, headers in ((200, {}), (400, {}), (200, {"content-encoding": "gzip"})):
            with self.subTest(status=status, headers=headers), patch.object(d, "_MAX_JSON", 200):
                body = Fragments(b"private" * 100, b"never read")
                self.response = httpx.Response(status, headers=headers, stream=body)
                result = await self.call("list_agents")
                self.assertFalse(result["sent"])
                self.assertEqual(result["code"], "rejected" if status == 400 else "response_limit")
                self.assertNotIn("private", json.dumps(result))
                self.assertLessEqual(body.read, 1)
                self.assertTrue(body.closed)

    async def test_cancel_releases_runner_and_closes_response(self):
        blocked = asyncio.Event()
        self.response = sse(blocked)
        with patch.object(d, "_RUNS", asyncio.Semaphore(1)):
            task = asyncio.create_task(self.call("run_workflow", APP, {}))
            await asyncio.wait_for(blocked.wait(), timeout=3)
            self.assertTrue(d._RUNS.locked())
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertFalse(d._RUNS.locked())
            self.assertTrue(self.response.is_closed)

    async def test_total_deadline_keeps_progress_even_while_messages_arrive(self):
        budget = asyncio.timeout(None)
        started = stream({"event": "workflow_started", "workflow_run_id": RUN}).content

        class Heartbeats(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield started
                budget.reschedule(asyncio.get_running_loop().time())
                while True:
                    yield b": heartbeat\n"
                    await asyncio.sleep(0)

        self.response = httpx.Response(200, stream=Heartbeats(), headers={"content-type": "text/event-stream"})
        timeout = asyncio.timeout
        with patch.object(d.asyncio, "timeout", side_effect=lambda n: budget if n == 150 else timeout(n)) as deadline:
            result = await self.call("run_workflow", APP, {})
        deadline.assert_any_call(150)
        self.assertTrue(budget.expired())
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["run_id"], RUN)
        self.assertTrue(self.response.is_closed)

    async def test_default_run_hides_model_and_workflow_output(self):
        self.response = ok({"status": "succeeded", "outputs": {"text": "hidden"}, "run_id": RUN})
        workflow = await self.call("run_workflow", APP, {}, details=False)
        self.assertEqual(workflow["run_id"], RUN)
        self.assertNotIn("hidden", json.dumps(workflow))
        self.response = stream({"event": "error", "message": "hidden"})
        agent = await self.call("run_agent", AGENT, "preview", details=False)
        self.assertEqual(agent["status"], "failed")
        self.assertNotIn("hidden", json.dumps(agent))

    async def test_diagnostics_do_not_repeat_http_requests_even_in_details(self):
        for error in ('POST https://internal.test/path?key=hidden', {"headers": {"X-Private": "hidden"}}):
            with self.subTest(error=error):
                self.response = stream({"event": "error", "message": error})
                result = await self.call("run_workflow", APP, {})
                self.assertEqual(result["status"], "failed")
                self.assertTrue(result["truncated"])
                self.assertNotIn("hidden", json.dumps(result))

    async def test_webhook_checks_configuration_before_any_poll(self):
        for key, value in (("method", "GET"), ("content_type", "text/plain"), ("status_code", 422)):
            with self.subTest(key=key):
                self.graph = graph(webhook=True)
                self.graph["nodes"][0]["data"][key] = value
                result = await self.call("run_workflow", APP, {})
                self.assertFalse(result["sent"])
                if key == "status_code":
                    self.assertEqual(result["delivery"], "not_sent")
        self.assertFalse(any(r.method == "POST" for r in self.requests))

    async def test_invalid_start_graph_is_not_executed(self):
        self.graph["edges"][0]["target"] = "missing"
        result = await self.call("run_workflow", APP, {})
        self.assertIn("validate_workflow", result["error"])
        self.assertFalse(result["sent"])
        self.assertFalse(any(r.method == "POST" for r in self.requests))

    async def test_webhook_may_have_accepted_event_despite_http_error(self):
        self.graph = graph(webhook=True)
        self.polls = [ok({"status": "waiting"})]
        self.delivery_status = 422
        result = await self.call("run_workflow", APP, {})
        self.assertEqual(self.deliveries, 1)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["delivery"], "unknown")
        self.assertEqual(result["next_read"], "get_run_logs")
        self.assertNotIn("hidden", json.dumps(result))
        self.assertEqual(sum(r.url.path.endswith("/trigger/run") for r in self.requests), 1)

    async def test_webhook_observes_retry_in_and_sends_only_one_event(self):
        self.graph = graph(webhook=True)
        self.delivery_status = self.graph["nodes"][0]["data"]["status_code"] = 202
        self.polls = [ok({"status": "waiting", "retry_in": 2000}) for _ in range(10)]
        self.polls.append(ok({"status": "succeeded", "run_id": RUN}))
        with patch.object(d.asyncio, "sleep") as pause:
            result = await self.call("run_workflow", APP, {})
        self.assertEqual(self.deliveries, 1)
        self.assertEqual(result["status"], "succeeded")
        self.assertEqual(result["delivery"], "acknowledged")
        self.assertEqual(result["run_id"], RUN)
        self.assertEqual([c.args for c in pause.await_args_list], [(2.0,)] * 10)

    async def test_concurrent_webhook_test_cannot_poll_same_listener(self):
        self.graph = graph(webhook=True)
        self.polls = [ok({"status": "waiting"}), ok({"status": "succeeded", "run_id": RUN})]
        blocked, release = asyncio.Event(), asyncio.Event()

        async def route(request):
            if request.url.path == "/triggers/webhook-debug/hook":
                blocked.set()
                await release.wait()
            return self.route(request)

        with patch.object(self.transport, "handler", route):
            first = asyncio.create_task(self.call("run_workflow", APP, {}))
            try:
                await asyncio.wait_for(blocked.wait(), timeout=3)
                second = await self.call("run_workflow", APP, {})
                self.assertFalse(second["sent"])
                self.assertIn("in progress", second["error"])
            finally:
                release.set()
                previous = await first
        self.assertEqual(previous["status"], "succeeded")
        self.assertEqual(self.deliveries, 1)

    async def test_rejection_local_validation_and_unknown_are_distinct(self):
        local = await self.call("create_workflow", "")
        self.assertFalse(local["sent"])
        self.assertEqual(local["code"], "invalid_input")
        self.assertNotIn("may have", local["error"])
        self.response = ok({}, 403)
        denied = await self.call("create_workflow", "demo")
        self.assertTrue(denied["sent"])
        self.assertEqual(denied["code"], "rejected")
        self.response = ok({}, 503)
        unknown = await self.call("create_workflow", "demo")
        self.assertTrue(unknown["sent"])
        self.assertEqual(unknown["code"], "unknown")
        self.assertEqual(unknown["next_read"], "list_workflows")
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 2)

    async def test_create_followed_by_failed_verification_preserves_id(self):
        with patch.object(self, "extra", side_effect=[ok({"id": AGENT}), httpx.ReadTimeout("sensitive")]):
            reply = await self.call("create_agent", "demo")
        self.assertEqual(reply["agent_id"], AGENT)
        self.assertEqual(reply["code"], "partial")
        self.assertEqual(reply["phase"], "verify")
        self.assertFalse(reply["verified"])
        self.assertEqual(reply["next_read"], "get_agent")
        self.assertNotIn("sensitive", json.dumps(reply))
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 1)

    async def test_failed_draft_read_after_save_does_not_report_saved_false(self):
        draft = {"graph": self.graph, "hash": "1"}
        replies = [ok(draft), ok(draft), ok({"hash": "2"}), httpx.ReadError("hidden")]
        with patch.object(self, "extra", side_effect=replies):
            result = await self.call("patch_workflow", APP, "out", {"title": "Result"}, d._draft_hash(draft))
        self.assertEqual(result["code"], "partial")
        self.assertNotIn("saved", result)
        self.assertEqual(result["next_read"], "get_workflow")
        self.assertFalse(result["verified"])
        self.assertEqual(sum(r.method == "POST" for r in self.requests), 1)

    async def test_failed_api_tool_verification_only_suggests_reading_catalog(self):
        schema = {"schema_type": "openapi", "parameters_schema": [{"operation_id": "read", "method": "GET"}]}
        parsed = ("https://api.test", {"read": ("/item", {"summary": "Read"})})
        replies = [ok([]), ok(schema), ok({"result": "success"}), httpx.ReadError("hidden")]
        with patch.object(d, "_api_document", return_value=parsed), patch.object(self, "extra", side_effect=replies):
            result = await self.call("create_api_tool", "https://api.test/docs", "read", "Example")
        self.assertEqual(result["code"], "partial")
        self.assertEqual(result["phase"], "verify")
        self.assertEqual(result["next_read"], "list_api_tools")
        self.assertFalse(result["verified"])
        self.assertEqual(sum(r.url.path.endswith("/add") for r in self.requests), 1)

    async def test_agent_put_echo_mismatch_is_not_proof_of_no_write(self):
        state = {
            "agent": {"id": AGENT}, "variant": "agent_app",
            "agent_soul": {"model": {"model_provider": "vendor/plugin/demo", "model": "small"},
                           "prompt": {"system_prompt": "Previous instructions"}},
        }
        replies = [ok(state), ok({"result": "success", "errors": []}), ok(state), ok(state)]
        with patch.object(self, "extra", side_effect=replies):
            result = await self.call("update_agent", AGENT, d._agent_hash(state), "New instructions")
        self.assertIn(result["code"], ("partial", "unknown"))
        self.assertEqual(result["next_read"], "get_agent")
        self.assertFalse(result["verified"])
        self.assertNotIn("saved", result)
        self.assertEqual(sum(r.method == "PUT" for r in self.requests), 1)
