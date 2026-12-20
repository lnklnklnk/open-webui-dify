# Design and limits

## Connection boundary

Only the administrator configures the destination origin, trusted CA and workspace UUID. The settings form has no destination field. The model sees twenty operations. It receives no login, refresh, arbitrary request, publication or deletion operation.

Open WebUI [constructs UserValves before storing them](https://github.com/open-webui/open-webui/blob/v0.14.0/backend/open_webui/routers/tools.py#L1151-L1168). The synchronous validation step exchanges the email and password through Dify's HTTPS login route and checks the active workspace. It uses bounded HTTP timeouts. Avoid slow or unreachable login servers, since a synchronous validator may temporarily delay the WebUI worker. The password and email fields are excluded from serialization. Base64 is the login payload format. TLS provides transport security.

The [WebUI valve encryption helper](https://github.com/open-webui/open-webui/blob/v0.14.0/backend/open_webui/utils/valves.py#L23-L41) seals the session before the [user settings store](https://github.com/open-webui/open-webui/blob/v0.14.0/backend/open_webui/models/tools.py#L367-L404) encrypts the settings. This keeps the inner session opaque when WebUI returns a user's saved settings. Treat even sealed values as sensitive. The server, its administrators and installed native Python tools must be trusted.

## Session lifecycle

- Every operation reloads the record for the authenticated WebUI user and tool ID. A changed origin or workspace requires a new sign-in.
- The server's cookie lifetimes determine expiry. Both ordinary and `__Host-` cookie names are supported. Only a refresh call sends the refresh cookie.
- With five minutes or less left, the next invocation calls [Dify session refresh](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/auth/login.py#L468-L502). Dify [rotates the refresh token](https://github.com/langgenius/dify/blob/1.21.0/api/services/account/login_adapters.py#L217-L242). The tool persists the new set before proceeding.
- An in-process lock serializes renewal for a given user and tool. Use one WebUI worker for this release. Multiple processes or replicas require a shared lock or affinity that keeps a user's renewals on one worker.
- A rejected read can refresh once. Writes and test events are never replayed automatically. A timeout can mean the server already applied an operation. Check the draft or run history before acting again.
- The active workspace must match the pinned UUID. Dify governs the user's permissions. Do not share administrator credentials. Do not use the tool on an untrusted server or grant untrusted users the ability to edit installed Python tools.

## Draft editing

The editor works on a JSON graph. Read `get_workflow` first and supply the returned `draft_hash` with the complete graph. For large graphs, concatenate the `graph_json` pages only when their hashes match. A known missing draft returns the marker `new`. Other read failures block creation of a replacement draft.

The tool checks node and edge IDs, reachability, cycles, Start or trigger count, Agent v2 bindings and basic selectors. These checks cover a subset of Dify's rules. They cannot establish that a provider, prompt, plugin or workflow will execute successfully. A single entry and at least one End are required. Advanced graphs with multiple triggers, nested loops, iteration subgraphs or legacy Agent nodes are outside the supported editing subset.

The [draft sync endpoint](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow.py#L539-L585) receives the current hash, graph, features and conversation variables. The tool omits environment patches, checks the returned hash against a fresh read and keeps masked credential nodes unchanged. Configure credentials in Dify. Remove sensitive literals from diagrams, prompts, outputs and node errors before making them available to a model. Redaction is a secondary safeguard and cannot identify every secret.

## Agents

A standalone agent edit validates the proposed configuration and compares the current configuration fingerprint twice. Dify's agent composer has no atomic compare-and-swap for this write. Avoid concurrent editors on the same roster agent.

`get_agent_node` returns the node data for an inline copy. Saving it stages the graph, writes a workflow-only configuration through the [node composer](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/agent/composer.py#L141-L191) and verifies the returned snapshot binding. The copy includes the model, prompt and enabled API tool bindings with no private configuration. The returned snapshot must have matching provider IDs, tool names and enabled flags. Use `bind_agent` for an already published roster agent. Inline creation and webhook setup can require multiple calls. A result with `complete: false` means a draft already exists and setup must be inspected before retrying.

If the deployment disables standalone Preview, `run_agent` reports that restriction. Use a workflow test when appropriate. The tool never falls back to an agent-building conversation.

## Swagger import and agent tools

The operator selects permitted GET templates at render time. `read_api_docs` accepts a configured origin, its Swagger UI route or the OpenAPI JSON URL. A separate, cookie-free HTTP client fetches the JSON from the configured origin. No redirects, URL credentials, custom headers or arbitrary schema URLs are accepted. Use only trusted sources. The client limits the decoded document to 1 MB.

`create_api_tool` reads that document again and constructs a new one-operation OpenAPI 3.0.3 schema. It keeps simple parameter definitions and top-level scalar response properties. It discards server overrides, examples, remote references and security definitions. Operations requiring authentication, request bodies or unsupported parameters are omitted. Dify parses the selected schema before registration. The tool checks the registered name against the current workspace catalog.

`add_agent_tools` accepts unique tool names or the exact provider ID and tool name joined by a colon in the returned `ref`. It checks the current agent hash and provider authentication, preserves prior entries and validates the whole configuration before saving. Existing workspace API providers are managed by Dify. Review their endpoints and permissions separately from the documentation import allowlist. Inline copies retain references to the workspace providers. Keep providers available for the lifetime of those copies.

## Webhook test path

The supported trigger is a single `trigger-webhook` with a JSON POST body. The tool supplies layout defaults and the raw event variable `_webhook_raw`. The output of a plain Agent v2 node is `text`.

1. Register the webhook through draft sync and read its ID from Dify's [trigger metadata](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow_trigger.py#L105-L127).
2. Poll the [draft trigger listener](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow.py#L1705-L1755). Stop if another event was already received.
3. Send the JSON once to the configured origin's [debug-only webhook path](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/trigger/webhook.py#L87-L118) with a fresh HTTP client, without console cookies. Ignore returned URL hosts for delivery and never follow redirects.
4. Poll for the result, then read the event stream. A missing terminal event yields an unknown outcome. Check run history. Do not share the debug listener with another tester during a run.

The debug endpoint is an event delivery route outside the Console API. All management and session requests use the Console API. No published webhook or personal access token is required.

## Run diagnostics

Call `get_run_logs` with an `app_id` to list up to five recent debug runs. Include a `run_id` to inspect the step count, the first five node errors and up to thirty node summaries. Long error and node lists can be returned as truncated previews. Check Dify's run history for the full details.

The connector selects the result fields and masks sensitive keys, known session values and recognized credential patterns before shortening the data. The `characters` count measures the redacted JSON. Streamed agent replies are assembled before masking because a credential can span multiple events. The tool displays up to 6,500 characters of the masked reply. If the original exceeds 65,536 characters, the tool discards it and displays an omission notice. A replacement event starts a new reply.

Webhook summaries list up to 24 output field names. Agent summaries show the first twenty named tool calls and their recorded statuses. A configured tool may never run, and a missing log is inconclusive. A successful call can still contain an application-level error. Compare the workflow result with the test case.

The summaries omit HTTP headers, raw webhook bodies, tool arguments, tool results and model streams. Node errors can contain sensitive text. Review them before sharing diagnostics.
