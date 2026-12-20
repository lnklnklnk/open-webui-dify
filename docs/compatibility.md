# Dify Workflows 3.0.0 compatibility (unreleased)

**Live integration remains unverified.** The offline suite loads the rendered Python file and simulates WebUI user settings, confirmations and Dify HTTP responses. Run the [staging checks](verification.md#staging-checks) before deployment and after changing either platform. The connector uses Dify's internal Console API.

| Open WebUI | Dify | Python on the WebUI server | Status |
| --- | --- | --- | --- |
| 0.14.3 | 1.21.0 | [3.11 or 3.12](https://github.com/open-webui/open-webui/blob/v0.14.3/pyproject.toml#L108) | Minimum WebUI version and staging target. The connector relies on [caller identity and socket ownership checks](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/socket/main.py#L2094-L2164). |

The [test lock](../requirements-dev.txt) targets Python 3.11 and 3.12 with HTTPX 0.29.0, Pydantic 2.14.4 and cryptography 51.0.1. A separate local check uses the HTTPX and Pydantic versions of the [WebUI 0.14.3 manifest](https://github.com/open-webui/open-webui/blob/v0.14.3/pyproject.toml#L9-L36) and an updated cryptography for synthetic sessions. See the [dated dependency review](security.md#dependency-review) for the differences and open host checks. Use WebUI's own update process for the server. The renderer needs only the Python standard library.

## Deployment requirements and limits

| Capability | Check before use |
| --- | --- |
| Single-file installation | Use a trusted WebUI server that allows in-process Python tools. The [Tool Sandbox](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tool_sandbox.py#L335-L341) rejects this tool's `requirements` header. |
| Personal sessions | Use one WebUI worker on one replica, encrypted `UserValves` (`ENABLE_VALVE_ENCRYPTION=true`) and a stable `WEBUI_SECRET_KEY`. Dify must allow [email and password sign-in](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/auth/login.py#L315-L332) over HTTPS. Saving the form can block the worker during sign-in. |
| Confirmations | Use an interactive WebUI chat over WSS for changes, tests and sharing details with the model. |
| Drafts and Agent v2 | Use one Start or webhook entry and at least one End. Inline copies require a model and instructions. Live links require an already published agent. Standalone Preview depends on the deployment. |
| Webhook debugging | The [debug route](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/trigger/webhook.py#L87-L118) and Console must share an origin. Use an isolated POST listener with a JSON body and expected 2xx response. Drafts can make real external calls. |
| OpenAPI import | Configure `--allow-get` at render time for unauthenticated GET operations. Creating a workspace provider requires [owner or administrator access and tool management permission](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/workspace/tool_providers.py#L699-L709). |

Before upgrading, read [migration and recovery](recovery.md). See [installation](../README.md#install), [design and limits](design.md) and [verification and rollout](verification.md).
