# Dify Workflows 2.3.1 compatibility

**Live integration remains unverified.** The offline suite loads the rendered Python file and simulates WebUI settings and Dify HTTP responses. Run the [staging checks](verification.md#staging-checks) before deployment and after changing either platform. The connector uses Dify's internal Console API.

| Open WebUI | Dify | Python on the WebUI server | Status |
| --- | --- | --- | --- |
| 0.14.0 | 1.21.0 | [3.11 or 3.12](https://github.com/open-webui/open-webui/blob/v0.14.0/pyproject.toml#L126) | Interface target. The [tool header](../dify_workflows.py) declares 0.14.0 as the minimum WebUI version. |
| 0.14.3 | 1.21.0 | [3.11 or 3.12](https://github.com/open-webui/open-webui/blob/v0.14.3/pyproject.toml#L108) | Recommended for staging because the [0.14.3 release](https://github.com/open-webui/open-webui/releases/tag/v0.14.3) includes security fixes. |

The offline test configuration uses Python 3.11.11 and 3.12.7 with HTTPX 0.28.1, Pydantic 2.13.4 and cryptography 48.0.1. These package versions match the manifests for [WebUI 0.14.0](https://github.com/open-webui/open-webui/blob/v0.14.0/pyproject.toml#L9-L37) and [0.14.3](https://github.com/open-webui/open-webui/blob/v0.14.3/pyproject.toml#L9-L36). Use the host's dependency management for deployment. The [renderer](../configure.py) needs only the Python standard library.

## Deployment requirements and limits

| Capability | Check before use |
| --- | --- |
| Single-file installation | Use a trusted WebUI server that allows in-process Python tools. The [Tool Sandbox](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tool_sandbox.py#L335-L341) rejects this tool's `requirements` header. |
| Personal sessions | Use one WebUI worker on one replica, encrypted user valves and a stable `WEBUI_SECRET_KEY`. Dify must allow [email and password sign-in](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/auth/login.py#L315-L332) over HTTPS. |
| Drafts and Agent v2 | Use one Start or webhook entry and at least one End. Inline copies require a model and instructions. Live links require an already published agent. Standalone Preview depends on the deployment. |
| Webhook debugging | The [debug route](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/trigger/webhook.py#L87-L118) and Console must share an origin. Send one JSON POST per test. Drafts can make real external calls. |
| OpenAPI import | Configure `--allow-get` at render time for unauthenticated GET operations. Creating a workspace provider requires [owner or administrator access and tool management permission](https://github.com/langgenius/dify/blob/1.21.0/api/controllers/console/workspace/tool_providers.py#L699-L709). |

See [installation](../README.md#install), [design and limits](design.md) and [verification and rollout](verification.md).
