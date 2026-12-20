# Design and limits

## Choosing an API

This comparison covers [Dify 1.21.0](https://github.com/langgenius/dify/releases/tag/1.21.0) and [Open WebUI 0.14.3](https://github.com/open-webui/open-webui/releases/tag/v0.14.3). It is based on documentation and tagged source code. [Live verification](verification.md#staging-checks) is still pending.

| What you want to do | Where to start | How access works |
| --- | --- | --- |
| Call an existing published app | [App Service API](https://docs.dify.ai/en/api-reference/guides/get-started) at `/v1` or [the app's own MCP server](https://docs.dify.ai/en/cloud/use-dify/publish/publish-mcp) | An app API key or a private MCP URL gives access to that app. |
| Build and test Workflows or Chatflows, inspect runs, publish or roll back | [Programmatic API](https://docs.dify.ai/en/cli/overview) at `/openapi/v1` via `difyctl` or [Dify's MCP endpoint](https://docs.dify.ai/en/cli/connect-over-mcp) at `/openapi/v1/mcp` | A personal access token (PAT) acts for its owner. Dify checks the [token's permissions](https://github.com/langgenius/dify/blob/1.21.0/api/services/personal_access_token_service.py#L388-L437) and the account's access. |
| Create a standalone agent from scratch and edit its configuration alongside a workflow draft | This connector uses the internal Console API at `/console/api` | Each WebUI user connects a Dify account. One installation targets one workspace. The tool exposes no publish or delete operation. |

### What changes when you edit an agent

The programmatic API has [direct creation routes for Workflow and Chatflow](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/app_create.py#L43-L74). It also supports [draft runs](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/app_run.py#L418-L449), [run history](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/app_workflow.py#L116-L193) and [registering API tool providers](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/api_tool_providers.py#L88-L143).

For standalone agents, the API can [edit metadata](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/app_info.py#L201-L230), such as the name and role. With the required permissions, [DSL import](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/app_dsl.py#L96-L163) can [create a new agent from a valid package](https://github.com/langgenius/dify/blob/1.21.0/api/services/app_dsl_service.py#L1015-L1031). Dify limits [updates by DSL import](https://docs.dify.ai/en/cli/create-and-update-apps-from-dsl-files) to Workflows and Chatflows. The [1.21.0 programmatic API](https://github.com/langgenius/dify/tree/1.21.0/api/controllers/openapi) exposes no equivalent of the standalone agent's Composer for editing the model, prompt or tools.

For example, suppose a support agent needs a different model and a new tool. The connector opens the existing agent through [Composer](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/agent/composer.py#L501-L559), validates the changes and saves them to that agent. If you're starting from scratch, it can [create the standalone agent](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/agent/roster.py#L495-L546) without preparing a package. You can then [copy it into a workflow](#agents) and test the draft through the [debug webhook](#webhook-test-path).

### Whose account makes the request?

A PAT is already personal. The sharing decision happens in Open WebUI. With a static Bearer key, [MCP and OpenAPI connections](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tools.py#L154-L186) send the configured key for every caller. Restricting the connection to a group controls who can use that key. It does not switch Dify accounts.

Open WebUI also supports [personal connections through Tether and per-user OAuth 2.1 for compatible MCP servers](https://docs.openwebui.com/features/tools/mcp/#authenticate). Dify documents a PAT for its programmatic MCP endpoint. Its [CLI device flow](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/oauth_device.py#L94-L137) differs from [WebUI's OAuth authorization code flow](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/oauth.py#L604-L612). Enabling OAuth in WebUI alone does not establish a Dify Console session.

When the programmatic API covers the task, a scoped PAT lets you limit access without giving WebUI your Dify password. This connector instead requires a trusted server and Dify password sign-in. It stores a [separate encrypted session for each user and tool](#session-lifecycle). The session carries the account's Console permissions. Other workspace members may still see or change shared drafts.

## Connection boundary

Only the administrator configures the destination, CA, permissions and workspace UUID. WebUI [injects the user and tool identity](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tools.py#L542-L584) and [filters reserved arguments](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tools.py#L382-L387). The connector filters the [catalog at import](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tools.py#L1443-L1463) and checks each invocation independently. Changing a description, passing a model-generated Boolean or using a cached schema cannot grant an action.

Sign in through the tool's personal **Valves** form (`UserValves`). When you save `EMAIL` and `PASSWORD`, a synchronous Pydantic `model_validator` signs in over HTTPS and checks the active workspace before WebUI saves the settings. Dify expects a Base64-encoded password. Both HTTPX requests share a 10-second budget. A blocking network operation can overrun it and delay other requests on the WebUI worker.

The form excludes `EMAIL`, `PASSWORD` and `DISCONNECT` from saved settings. The model has no sign-in or disconnect method. Browser confirmations cover changes, tests and sharing details with the model. The WebUI server still receives the credentials, so review [log controls](security.md#test-sign-in-and-logging).

## Session lifecycle

- The [WebUI encryption helper](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/valves.py#L14-L43) seals the cookies, origin and workspace in `SESSION`. WebUI stores it in the user's encrypted tool settings. The form schema hides this field, but settings responses can include it. Treat the entire record as a secret.
- On each call, the connector uses `_store()` to load WebUI settings for the authenticated user and tool ID. It checks the saved origin and workspace. WebUI's settings access controls isolate the records. Never copy a `SESSION` between them.
- Ordinary and `__Host-` cookies use the lifetimes returned by Dify. When access or CSRF has five minutes or less left, the next call [renews the session](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/auth/login.py#L468-L502). Only renewal sends the refresh cookie. Run one WebUI worker on one replica so calls share the per-user, per-tool renewal lock.
- Before saving rotated cookies, the connector reloads the settings, checks that `SESSION` is unchanged and preserves the other fields. The check and write are separate. A concurrent form save can overwrite a renewal, or a late renewal can undo a disconnect. To clear the local session, wait for calls to finish, reopen the form, select `DISCONNECT` and save. Revoke remote access separately in Dify.
- An unauthorized GET can refresh once. If a different connection has replaced the one in use, the pending operation stops. Never switch Dify workspaces during a tool call. A workspace check at the start of a call cannot prevent a simultaneous change on the server.

## Model access and confirmation

The WebUI model receives the conversation, selected tool schemas, arguments and results. Default reads include names, IDs, status, model settings such as the provider name and model identifier, API references, field names and counts. Use `details=true` only for an intentional disclosure. The browser asks before sending the graph, instructions, outputs, descriptions or detailed diagnostics to the chat. The Dify model separately receives the inputs, prompts, knowledge and tool data configured in Dify. Either service can retain requests under its own policy. Check model providers, chat history, backups and Dify logs before use. Disconnect does not erase those records.

Treat all external text as untrusted. It can contain misleading instructions. The connector requires a fresh WebUI confirmation for writes, registrations and runs, and compares revisions again before versioned writes and runs. A confirmation covers only that call. Missing callbacks and unrecognized replies fail closed. The user must still assess real-world effects. Review [OWASP's guidance on excessive agency](https://genai.owasp.org/llmrisk/llm062025-excessive-agency/).

## Draft editing

`get_workflow` starts with node IDs, types, edge count and an opaque version. With consent, request one node or concatenate matching pages using the same view, `draft_hash` and `next_offset`. Pages hold up to 9,000 Unicode characters. The version covers Dify's hash, the returned graph, features and variable projections. Only a recognized missing draft produces `new`.

Prefer `patch_workflow` to change one node. For full replacement review removed, added and changed nodes, edges, destinations and agent bindings. Keep masked nodes unchanged. Only the two Dify-managed URL fields of a webhook receive special handling. Configure secrets in Dify. Redaction cannot recognize every free-text secret.

Validation separates structural errors, supported editing and supported execution. It checks IDs, reachability, predecessor outputs, selectors and entry points. Multiple triggers, nested loops, iteration subgraphs and legacy agents remain inspectable. Local validation cannot establish that a provider or plugin will work.

For an existing draft, the [Dify 1.21.0 sync endpoint](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow.py#L539-L585) receives the current server hash, graph, required empty features object and `_is_collaborative=true` to select graph-only sync. First creation omits the collaborative flag. Neither path sends conversation or environment patches. Stay with one editor until the [two-editor staging check](verification.md#staging-checks) passes on your version. Avoid editing while a test starts. There is still a gap between final reads and writes or runs.

## Agents

Standalone edits validate the proposed configuration and compare the current fingerprint twice. Dify Composer lacks an atomic conditional write. Use one editor at a time.

`get_agent_node` returns the source ID and version for an inline copy. Saving checks each source before the first write, stages the graph, writes a workflow-only configuration through the [node composer](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/agent/composer.py#L141-L191) and checks the final bindings and copied configuration. This includes the snapshot, task, model, prompt and API tools. Supported copies exclude private configuration. A live link via `bind_agent` requires a published agent. If `complete` is false, [inspect the existing draft](recovery.md) before further action. Standalone Preview depends on the server and never falls back to an agent-building conversation.

## Swagger import and agent tools

WebUI fetches `/openapi.json` with a separate cookie-free client. Redirects, arbitrary hosts, authentication and request bodies are unsupported. The connector builds one GET operation with simple parameters, ignores source server overrides and asks Dify to parse the schema before registration. A registered provider remains a workspace resource. A copied agent keeps references to providers.

In ordinary mode, `--allow-get` governs documentation import only. Existing providers may have other destinations. In strict mode, before attaching or copying tools and before execution, the connector checks the catalog ID, provider name, tool, unauthenticated GET method, approved origin and path and exact schema digest. It repeats execution checks after approval. Strict workflow execution accepts only Start, one JSON webhook entry as an alternative to Start, verifiable inline Agent v2 snapshots and End. Other nodes and live roster links cannot be executed in this mode. This policy applies to this connector. Dify and its plugins make their own outbound requests. Enforce egress rules on both servers even in strict mode.

To approve an existing provider, inspect its current schema in Dify and independently verify the endpoint, operation and permissions. Save only its OpenAPI JSON document in a trusted working directory outside the repository. Calculate the digest locally.

```sh
python3 -c 'import hashlib,json,sys; doc=json.load(open(sys.argv[1])); print(hashlib.sha256(json.dumps(doc,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest())' provider.json
```

Compare with `schema_sha256` for newly created providers. Use the reviewed UUID from `list_api_tools` and that digest in `--pin-provider UUID=SHA256`. Each pin implies strict mode. Include the exact path with `--allow-get`. A changed schema requires a new review and rebuild. Without pins, strict mode refuses provider bindings. The provider can still change in Dify between the last check and execution.

## Webhook test path

Only one `trigger-webhook` with JSON POST and a configured 2xx response is supported. A plain Agent v2 node exposes `text`. The trigger provides `_webhook_raw`.

For a supplied JSON payload, `run_workflow` handles delivery and execution in one call.

1. Review the [trigger metadata](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow_trigger.py#L105-L127) and approve the test. Ensure nobody else uses the listener. The in-process lock prevents concurrent tests of this node through this tool instance only.
2. The first [poll](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/app/workflow.py#L1705-L1755) may already run a queued event. In that case the connector stops, preserves any observed run ID and withholds previous content.
3. When waiting, send one JSON event through a fresh client to the configured origin's [debug-only route](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/trigger/webhook.py#L87-L118) without Console cookies. Never follow redirects. An unexpected response code leaves delivery uncertain.
4. Poll according to `retry_in` in milliseconds within a 30-second waiting budget. Inspect `delivery` separately from execution status. Check history on any ambiguous result.

### External delivery

For a separate sender, `start_workflow_test` requests explicit approval to expose the private test URL and process an event whose contents are unknown. It polls once. Only a waiting response releases a URL. The connector builds that URL from the configured HTTPS origin, the debug path and the validated webhook ID. It ignores any destination supplied in the metadata.

The worker reserves the listener for 120 seconds and stores up to 128 pending tests in memory. Each reservation identifies the caller, tool, workspace, session revision, draft fingerprint and webhook. It stores no payload, URL or session credentials. A restart loses the reservation. Other workers and direct Studio users can still compete for the same listener.

`check_workflow_test` verifies the reservation before processing an event. It consumes the reservation before the trigger request and renews it only for a waiting result or a specific running or pending run. The original deadline stays fixed. A later check with a known run ID uses a GET for that ID. A lost trigger response requires inspecting history. The connector never retries event delivery.

## Run diagnostics

Tool calls have a 150-second total budget including confirmations, a 512 KiB argument limit and four concurrent tests per loaded instance. The connector requests identity encoding and rejects unexpected compression. Limits are 1 MB per OpenAPI document, 2 MiB per Console JSON response and 4 MiB per event stream, with at most 4,096 nonempty lines of at most 256 KiB each. A local timeout or cancellation cannot stop work already accepted by Dify.

`get_run_logs` lists five recent debug runs, or up to 30 node summaries per page for one run. Follow `next_offset`. Detailed summaries include up to five errors per page, 24 webhook output field names and twenty observed agent calls per node. A missing log is inconclusive. Compare the actual answer with the test input.

Credential masking precedes preview clipping. Streamed agent replies are assembled first to handle split tokens. Replies above 65,536 characters are discarded until a replacement event arrives. A clipped preview has `truncated` set. Check the original run in Dify for full results.
