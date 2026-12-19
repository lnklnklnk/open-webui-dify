# Dify Workflows for Open WebUI

Build Dify workflow drafts, create Swagger API tools and configure Agent v2 from an Open WebUI chat. Each person signs in to their own Dify account. The tool uses the Dify Console API, with no personal access token, shared administrator credentials or separate integration service.

The target versions are **Open WebUI 0.14.0** and **Dify 1.21.0**. The Console API is an internal interface. Run the [staging checks](docs/verification.md) before deploying or changing either version. The offline suite simulates these interfaces.

## Install

1. Use a trusted Open WebUI server with native Python tools enabled. Set `ENABLE_VALVE_ENCRYPTION=true` and provide a stable, private `WEBUI_SECRET_KEY`. Restrict access to people authorized to edit and run Dify drafts.
2. Choose a Dify HTTPS origin reachable **from the Open WebUI server**. Both the Console and the debug webhook routes must be available on this origin. Identify the UUID of the teaching workspace. Use an account with the appropriate editor permissions.
3. Render a single file with the public site configuration. Replace the sample values below. The renderer uses only the Python standard library.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001
```

For a private certificate authority, add `--ca /path/to/ca.pem` with the public CA certificate. Keep the generated `build/` directory out of version control.

4. In Open WebUI, open **Workspace → Tools**, create a tool with a new ID such as `dify_workflows_v2` and paste the contents of `build/dify_workflows.py`. Save it privately and enable it for a test account. The server needs Python 3.11 or later, Pydantic 2 and HTTPX.
5. For an environment-based installation, set `DIFY_CONSOLE_URL`, `DIFY_WORKSPACE_ID` and optionally `DIFY_CONSOLE_CA_PEM` on the Open WebUI server and install the unrendered [dify_workflows.py](dify_workflows.py) instead. A rendered site takes precedence over these variables.

## Connect a personal account

1. Select the configured workspace in Dify. In Open WebUI, enable **Dify Workflows** in a chat with a tool-capable model.
2. Open the tool's personal controls under **Valves**. Enter the Dify email and password and save. Use this settings form only. Never put credentials in the chat.
3. Ask the model to list your workflows and available language models. The password fields clear after the server exchanges the credentials for a session.
4. To reconnect, enter the credentials again. To forget the connection, select **Disconnect** and save. This clears the stored connection in Open WebUI. A valid Dify session can still exist until it expires or is revoked in Dify.

The tool refreshes an active connection on demand when the access or CSRF cookie has five minutes or less left. If renewal fails because the refresh token has expired or been revoked, sign in again. There is no background polling for renewal.

## Try it

> Create a Dify agent that summarizes a support request and suggests its priority. Build a workflow that receives a JSON webhook, passes the request to the agent and returns its answer. Test it once with a fictional printer issue. Keep everything in draft.

An inline agent copy captures its model, instructions and supported API tool bindings. Changes to the original agent do not propagate to the copy. A live link requires an existing published roster agent. The tool has no publish or delete operation.

**Draft execution can make real external calls.** Use synthetic inputs and review existing nodes before testing. Enforcing access between students requires appropriate Dify accounts, roles and workspaces. Personal credentials alone do not isolate apps in a shared workspace.

## Swagger API tools

Add one `--allow-get` per trusted endpoint when rendering the tool. Use addresses reachable by both servers. Open WebUI reads the documentation and Dify calls the API at runtime.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001 \
  --allow-get 'https://inventory.example.org/hosts/{hostname}' \
  --allow-get 'https://inventory.example.org/records/{record_id}'
```

With those settings, a user can ask the model to create two tools from `https://inventory.example.org/docs`, attach them to a new agent and copy that agent into a draft. The integration retrieves the OpenAPI 3 JSON document at `/openapi.json`. It supports unauthenticated GET operations with simple path or query parameters. If no endpoint is configured, documentation import is disabled. A workspace owner or administrator with tool management permission must create providers.

Custom API providers are workspace resources and are created immediately. Keeping the agent and workflow in draft does not hide a provider from other authorized workspace members. Creating a provider does not execute its operation.

## Optional Mock SOC test events

For a training server that exposes Mock SOC, set `--mock-soc-origin` to an origin already configured through `--allow-get`. The generator is disabled by default.

```sh
python3 configure.py --url https://dify.example.org --workspace 00000000-0000-4000-8000-000000000001 \
  --allow-get 'https://training.example.org/api/cmdb/hosts/{hostname}' \
  --allow-get 'https://training.example.org/api/evidence/{evidence_id}' \
  --mock-soc-origin https://training.example.org
```

Ask the model to generate one single-file event and one mass-change event, test the draft with each, and inspect both runs. The model calls `generate_mock_alert` to obtain a new event, passes that event to `run_workflow` and reads `get_run_logs` with the run ID. The simulator stores a synthetic archive for a mass-change event. The workflow remains unpublished.

## Capabilities

| Purpose | Tool methods |
| --- | --- |
| Read API documentation and create or list tools | `read_api_docs`, `create_api_tool`, `list_api_tools` |
| Attach tools to an agent | `add_agent_tools` |
| Discover models | `list_models` |
| Manage workflow drafts | `list_workflows`, `create_workflow`, `get_workflow`, `validate_workflow`, `update_workflow` |
| Generate training data when configured | `generate_mock_alert` |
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
