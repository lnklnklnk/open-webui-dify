# Dify Workflows for Open WebUI

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Build Dify workflow drafts, create Swagger API tools and configure Agent v2 from an Open WebUI chat. Each person signs in to their own Dify account. The tool uses the Dify Console API, with no personal access token, shared administrator credentials or separate integration service.

**2.3.1 · Unreleased** · [Changelog](CHANGELOG.md) · [Compatibility](docs/compatibility.md) · [Staging checks](docs/verification.md#staging-checks)

> [!WARNING]
> The v2.3.0 pre-release can expose sensitive fields in shortened results. Use the corrected source on `main` and rebuild any site-specific copy. Test with synthetic data in a disposable workspace. Free text can still contain secrets, and draft runs can call external services. Live integration with Dify's internal Console API still needs verification.

## Install

Download and extract the [source archive from main](https://github.com/lnklnklnk/open-webui-dify/archive/refs/heads/main.zip). Open the directory containing `configure.py` and `dify_workflows.py`. Check the [compatibility matrix](docs/compatibility.md) before installing.

1. Use a trusted HTTPS Open WebUI server with native Python tools, one worker and one replica. The target WebUI versions use Python 3.11 or 3.12, Pydantic 2 and HTTPX. Set `ENABLE_VALVE_ENCRYPTION=true` and provide a stable, private `WEBUI_SECRET_KEY`. Restrict access to people authorized to edit and run Dify drafts.
2. Choose a Dify HTTPS origin reachable **from the Open WebUI server**. Webhook debugging also needs the debug route on this origin. Identify the workspace UUID and use a Dify account with password sign-in and appropriate editor permissions.
3. Choose one of the two installation methods below.

### Render a site-specific file

Replace the sample values and run this command in the extracted directory. The renderer uses only the Python standard library.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001
```

For a private certificate authority, add `--ca /path/to/ca.pem` with the public CA certificate. Install `build/dify_workflows.py`. Keep the generated `build/` directory out of version control and release archives.

### Use server environment variables

Set `DIFY_CONSOLE_URL`, `DIFY_WORKSPACE_ID` and optionally `DIFY_CONSOLE_CA_PEM` on the Open WebUI server. Install the unrendered [dify_workflows.py](dify_workflows.py). A rendered file pins the origin and workspace. If you omit `--ca`, it still reads `DIFY_CONSOLE_CA_PEM` from the environment.

### Load the chosen file in Open WebUI

Open **Workspace → Tools**, create a tool with a new ID such as `dify_workflows_v2` and paste the entire chosen file. Save it privately and grant the test account read access without permission to edit Python. Use the [staging checks](docs/verification.md#staging-checks) after installation and after any platform upgrade.

## Connect a personal account

1. Select the configured workspace in Dify. In Open WebUI, enable **Dify Workflows** in a chat with a tool-capable model.
2. Open the tool's personal controls under **Valves**. Enter the Dify email and password and save. Use this settings form only. Never put credentials in the chat.
3. Ask the model to list your workflows and available language models. The password fields clear after the server exchanges the credentials for a session.
4. To reconnect, enter the credentials again. To forget the connection, select **Disconnect** and save. This clears the stored connection in Open WebUI. A valid Dify session can still exist until it expires or is revoked in Dify.

The tool refreshes an active connection on demand when the access or CSRF cookie has five minutes or less left. If renewal fails because the refresh token has expired or been revoked, sign in again. There is no background polling for renewal.

## Try it

> Create a Dify agent that summarizes a support request and suggests its priority. Build a workflow that receives a JSON webhook, passes the request to the agent and returns its answer. Test it once with a fictional printer issue. Keep everything in draft.

An inline agent copy captures its model, instructions and supported API tool bindings. Changes to the original agent do not propagate to the copy. A live link requires an existing published roster agent. The tool has no publish or delete operation.

**Draft execution can make real external calls.** Use synthetic inputs and review existing nodes before testing. Control access through Dify accounts, roles and workspaces. Personal credentials alone do not isolate apps in a shared workspace.

## Swagger API tools

Add one `--allow-get` per trusted endpoint when rendering the tool. Use addresses reachable by both servers. Open WebUI reads the documentation and Dify calls the API at runtime.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001 \
  --allow-get 'https://inventory.example.org/products/{sku}' \
  --allow-get 'https://inventory.example.org/warehouses/{warehouse_id}'
```

With those settings, a user can ask the model to create two tools from `https://inventory.example.org/docs`, attach them to a new agent and copy that agent into a draft. The integration retrieves the OpenAPI 3 JSON document at `/openapi.json`. It supports unauthenticated GET operations with simple path or query parameters. If no endpoint is configured, documentation import is disabled. A workspace owner or administrator with tool management permission must create providers.

Custom API providers are workspace resources and are created immediately. Keeping the agent and workflow in draft does not hide a provider from other authorized workspace members. Creating a provider does not execute its operation.

## Inspect a draft run

Ask the model to inspect the run ID returned by `run_workflow`. With that ID, `get_run_logs` reports node statuses and errors, webhook output field names and recorded agent tool calls. Without a run ID, it lists the five most recent debug runs for the workflow.

## Capabilities

| Purpose | Tool methods |
| --- | --- |
| Read API documentation and create or list tools | `read_api_docs`, `create_api_tool`, `list_api_tools` |
| Attach tools to an agent | `add_agent_tools` |
| Discover models | `list_models` |
| Manage workflow drafts | `list_workflows`, `create_workflow`, `get_workflow`, `validate_workflow`, `update_workflow` |
| Test and inspect drafts | `run_workflow`, `get_run_logs` |
| Manage standalone agents | `list_agents`, `create_agent`, `get_agent`, `validate_agent`, `update_agent`, `run_agent` |
| Integrate Agent v2 nodes | `get_agent_node`, `bind_agent` |

See [design and limits](docs/design.md) for session handling, graph validation and webhook debugging.

## Development

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
```

The tests use synthetic IDs, an in-memory settings store and HTTPX mock transports. They need no account, token or running Dify installation.

## License

[MIT License](LICENSE) © 2026 Alexander Eroshkin.

Both the source and rendered tool include the full license. Keep the notice when sharing either file.
