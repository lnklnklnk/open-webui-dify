# Dify Workflows for Open WebUI

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Build and test Dify workflows and agents from an Open WebUI chat. Open the resulting draft in Dify to inspect the graph, refine the agent and decide when to publish. The whole connector runs as one Python tool inside Open WebUI.

![Three users have separate Dify sessions in Open WebUI. A chat request creates a ticket triage workflow with a webhook, an agent, a tool and a reply.](docs/images/open-webui-dify-workflow.png)

**3.0.0 · Unreleased** · [Changelog](CHANGELOG.md) · [Compatibility](docs/compatibility.md) · [Staging checks](docs/verification.md#staging-checks)

> [!WARNING]
> The v2.3.0 pre-release can expose sensitive fields in shortened results. Use a reviewed 3.0.0 source snapshot and rebuild any site-specific copy. Test with synthetic data in a disposable workspace. Free text can still contain secrets, and draft runs can call external services. Live integration with Dify's internal Console API still needs verification.

## Why this connector exists

**Edit the agent itself.** I wanted to create a standalone Dify agent from scratch, change its model and instructions, attach API tools, then test a copy as an Agent v2 node in a workflow. The connector uses the same internal Console API as the Dify editor. It can save the draft, send a test event to its debug webhook and show which tools the agent called.

**One installation, individual accounts.** I also wanted each person on a shared Open WebUI server to work with their own Dify permissions. A shared connection with a static Bearer token sends the same credential for everyone. With this tool, the administrator sets the Dify server and workspace once. Each user signs in through the tool's personal Valves. Open WebUI stores an encrypted Dify session in that user's settings. The tool renews it on demand. Nobody needs to generate or share a token.

### Why we use the Console API today

In Dify 1.21.0, a personal access token (PAT) lets you [build and test workflows over MCP](https://docs.dify.ai/en/cli/connect-over-mcp), inspect runs and [register custom API tools](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/openapi/api_tool_providers.py#L109-L151) in a workspace.

Suppose you register a product lookup tool and want your existing support agent to use it. Dify's programmatic API has no direct operation to attach that tool to an existing standalone agent. Importing an agent package [creates a new agent](https://github.com/langgenius/dify/blob/1.21.0/api/services/app_dsl_service.py#L1015-L1031). This connector uses the Console's [Agent Composer](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/agent/composer.py#L501-L559) to update the same agent's tools, model and instructions in place.

**We plan to switch to per-user PATs** once Dify's programmatic API supports these edits, including attaching tools to existing agents. Each person will be able to limit the connector's access without giving Open WebUI their Dify password. Until then, use a trusted WebUI server and recheck Console API compatibility after Dify upgrades.

[Compare the APIs, agent import options and per-user sign-in methods](docs/design.md#choosing-an-api).

## Install

### Check the deployment first

- Use [Open WebUI 0.14.3 and Dify 1.21.0](docs/compatibility.md) as staging targets. You need a trusted WebUI server with native Python tools, Python 3.11 or 3.12, an interactive browser session, one worker and one replica. The sandboxed loader cannot run this tool. Live integration is pending.
- Require HTTPS and WSS to WebUI and HTTPS from its server to Dify. Set `ENABLE_VALVE_ENCRYPTION=true` and a private, persistent `WEBUI_SECRET_KEY` in the WebUI server process. Disable credential, body and socket capture. Follow the [security checklist](docs/security.md) before signing in.
- Dify must accept email and password sign-in. Select the target workspace in Dify. In the **same authenticated browser**, open `/console/api/workspaces/current/summary` on your Console API origin. Copy only the [top-level `id`](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/workspace/workspace.py#L290-L303) UUID. If the route requires extra headers, use the Response tab of the existing summary request in Developer Tools. Never export network traffic, cookies or headers.
- The WebUI chat model needs tool calling. Agent v2 separately needs a model available **inside Dify**. A simple Start → End test needs no Dify model.
- Review the [release archives](https://github.com/lnklnklnk/open-webui-dify/releases) and [security policy](SECURITY.md). **3.0.0 is unreleased.** For staging from a reviewed commit, extract its source archive and open the root containing `configure.py`, `LICENSE` and `dify_workflows.py`. Check the commit, tool version header, license and [checksums](docs/verification.md#release-archive-checks). Do not deploy the old v2.3.0 pre-release.

Choose **one** installation path. Both default to read access. Personal sign-in is available in every profile.

### Render a site-specific file

Run the standard-library renderer from the source root. Substitute your site values.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001
```

Install **`build/dify_workflows.py`**. Anyone who can inspect the code can see the site settings. Keep the file internal. For updates, review the new source, rerun the same command with your site options and replace the entire installed code. Never publish `build/`.

### Use server environment variables

Set `DIFY_CONSOLE_URL` and `DIFY_WORKSPACE_ID` in the environment of the **WebUI backend**, then restart the worker. Install **[dify_workflows.py](dify_workflows.py)** from the source root. Server operators and native Python extensions can access these settings. Replace the template on upgrade. Re-save the tool after changing permissions so WebUI refreshes its catalog.

### Configuration

| Renderer | WebUI server environment | Meaning |
| --- | --- | --- |
| `--url` | `DIFY_CONSOLE_URL` | HTTPS origin reachable from WebUI. Omit paths and credentials. Webhook debugging needs the debug route on this origin. |
| `--workspace` | `DIFY_WORKSPACE_ID` | One Dify workspace UUID per installation. |
| `--ca` | `DIFY_CONSOLE_CA_PEM` | Optional public CA bundle. Supply a file to the renderer or PEM text with real newlines or literal `\n` in the environment. An omitted or empty rendered CA falls back to the environment, then system trust. Applies to Dify and its debug route only. |
| `--enable` | `DIFY_PERMISSIONS` | List every allowed group. Repeat the flag or use comma-separated names without spaces. Rendered permissions take precedence. |
| `--allow-get` | Render only | One approved API GET template per flag. Controls documentation import. Strict mode also checks the endpoint before use. |
| `--strict-tools`, `--pin-provider` | Render only | Limit agents and execution to verified configurations. See [API tools](#swagger-api-tools). |

### Load the chosen file in Open WebUI

1. As a trusted administrator, go to **Workspace → Tools** and paste the chosen file under a private ID such as `dify_workflows_v3`. Review the code before saving. Give ordinary users **read** access to the tool without permission to edit Python. Test those permissions with a non-admin account.
2. Start with `read`. For draft authoring add `--enable read --enable edit` to the render command, or set `DIFY_PERMISSIONS=read,edit`. Add `run` separately to test. Restrict `register` to trusted operators. Separate tool IDs with different access grants can serve different groups.
3. Review [upgrade and recovery](docs/recovery.md) for existing installations. Run the [staging checks](docs/verification.md#staging-checks) before wider use.

## Connect a personal account

1. Select the configured workspace in Dify. In Open WebUI, open the **personal Valves** for **Dify Workflows**.
2. Enter your Dify email in `EMAIL` and password in `PASSWORD`. Leave `DISCONNECT` off and save. The tool exchanges the credentials for an encrypted session before WebUI saves your settings. Never send credentials in chat.
3. Enable the tool in a chat. To reconnect, enter your credentials again in personal Valves. To forget the connection, select `DISCONNECT` and save. Revoke active sessions separately in Dify.

An existing 2.x session can be reused with the same tool ID, origin, workspace and encryption key. Treat even the encrypted `SESSION` value as a secret. See [session handling and limits](docs/design.md#session-lifecycle).

## Try it

Use a disposable workspace. Begin with `read`.

> List my Dify workflows. Show names and IDs only. Do not change or run anything.

Expect `workflows` and `has_more`. An empty list is valid. Next, with `read,edit` enabled, ask for a single draft.

> Create one workflow named Echo check. Start takes a text input called message. Connect it directly to End. Return the original message as echo. Save the draft, tell me its app_id and stop before running.

Review each WebUI confirmation. Expect a new `app_id`, then `saved: true`, `complete: true` and a new `draft_hash`. Open **Dify Studio → Echo check**. Confirm that End selects Start's `message`, one draft exists and the run history is empty.

### Optional test run

**Draft runs can contact external systems and spend model quota. Even the first webhook poll can execute an older event.** Inspect the graph and use an isolated workspace. Enable `run` only for approved testers.

> Test Echo check once with message equal to alpha. Return the run ID and the value of echo. Ask before sharing the output.

Approve only the expected operation and data. Inspect the returned run ID in Dify Studio. Repeat separately with `beta`. End must return `alpha` first and `beta` second. Stop on an unknown result and [inspect history](docs/recovery.md) before any retry.

When a separate application sends the event, [start an external webhook test](docs/methods.md#test-a-webhook-with-an-external-sender). Approve sharing the private debug URL with the model, have the application send one event and check the same test until Dify reports a result. Use `run_workflow` when you already have the JSON body.

For Agent v2 and webhooks, follow the [staging scenarios](docs/verification.md#model-acceptance-check). The connector can copy a draft agent or link a published one. It has no publish or delete operation.

## Swagger API tools

The operator can approve an unauthenticated GET import from an OpenAPI 3 document. WebUI fetches `/openapi.json` using its normal certificate trust. Dify must be able to reach the endpoint independently at runtime.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001 \
  --enable read --enable register --allow-get 'https://inventory.example.org/products/{sku}'
```

Use `read_api_docs` with `https://inventory.example.org/docs`. Creating a provider needs a separate human confirmation and Dify tool management permission. The resource is visible across the workspace immediately. Review the saved schema and provider UUID before trusting either.

By itself, `--allow-get` limits **import**. To constrain agent attachment, copying and runs, use a separate rendered tool with `--strict-tools`, approved `--allow-get` paths and one `--pin-provider UUID=SHA256` for each verified provider. See [how to verify a pin and the limits of enforcement](docs/design.md#swagger-import-and-agent-tools). Keep outbound network controls on both servers.

## Inspect a draft run

Ask for `get_run_logs` with the workflow ID and, if known, the run ID. Without a run ID it lists up to five recent debug runs. Explicitly approve `details=true` to inspect errors, webhook field names or observed API tool calls. The chat model and its provider can receive that content.

## Capabilities

The [method reference](docs/methods.md) covers inputs, effects, outputs and recovery. The [design notes](docs/design.md) explain session storage and data flow.

| Permission | Available methods |
| --- | --- |
| `read` | `list_models`, `list_workflows`, `get_workflow`, `validate_workflow`, `get_run_logs`, `list_agents`, `get_agent`, `validate_agent`, `get_agent_node`, `read_api_docs`, `list_api_tools` |
| `edit` | `create_workflow`, `patch_workflow`, `update_workflow`, `create_agent`, `update_agent`, `add_agent_tools`, `bind_agent` |
| `run` | `run_workflow`, `start_workflow_test`, `check_workflow_test`, `run_agent` |
| `register` | `create_api_tool` |

## Development

Use Python 3.11 or 3.12 in a fresh checkout.

```sh
python3 scripts/check_distribution.py
python3 -m venv .venv
.venv/bin/python -m pip install --require-hashes --only-binary=:all: -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/check_links.py
```

Tests use synthetic data, in-memory WebUI settings and simulated HTTP responses. The [dependency review](docs/security.md#dependency-review) separates test versions from the host image.

## License

[MIT License](LICENSE) © 2026 Alexander Eroshkin.

Both the source and rendered tool include the full license. Keep the notice when sharing either file.
