# Upgrade and recovery

## Move from 2.x

1. Stop new calls. Review any earlier exposures with the [security policy](../SECURITY.md). In particular, retire the 2.3.0 pre-release. Check which users could read chat history, traces and model requests containing shortened results.
2. While the old trusted tool is still accessible, use its personal **Disconnect** setting for each connection, then revoke the corresponding sessions in Dify. If the code cannot be trusted, disable it immediately and use Dify's account controls or a Dify administrator for revocation. Remove obsolete personal settings through an approved WebUI administration process. Never copy a stored `SESSION`.
3. Check permissions, network policy, encrypted storage, key management and log controls against the [operator guide](security.md). Review the new source, select [one installation path](../README.md#install) and install under a **new private ID**. Every user signs in again. Begin with `read` and grant additional capabilities only after staging. Reopen chats after changing the tool or its schema.
4. Test with two accounts. Check that the selected workspace, visible objects and session ownership match. Replace any prompts relying on raw Dify hashes, whole-graph reads, automatic runs or old field names. Check the [method reference](methods.md).

For an update within 2.x, check the target security status first. There is no supported stable 2.x release. If maintaining a private patch, preserve the original tool ID, workspace, key and CA only when the storage format and trust boundary are unchanged. Re-render from the reviewed patch or replace the unrendered file, then check login and rotation. A format or trust change requires revocation and a fresh connection. Do not reinstall a vulnerable version to recover a session.

## Read the result before taking action

`sent` indicates an attempted Dify change or test, including a listener poll. Reads, sign-in, session renewal, disconnect and validation can involve HTTP or local state even when it is false. `verified` reports whether there was evidence of the outcome. A null value means no verification was applicable or performed. Check `code`, `phase`, any returned ID and `next_read` together.

| Symptom | Safest next step |
| --- | --- |
| Missing method, denied permission or cancelled confirmation | Check the installed profile, WebUI grants and Dify role. Re-save a changed catalog. An interactive chat is required for confirmation. Never put credentials or consent in a tool argument. |
| No sign-in dialog, unmasked text or timeout | Cancel. Check browser support, HTTPS, WSS, the target WebUI version, the host timeout and encryption. Test again with a disposable account. |
| Login failed, 401, expired or changed connection | Select the pinned workspace in Dify. Wait at least 15 seconds between login attempts. Call `connect_dify` and start with a read. If a change was already attempted, check its outcome first. |
| 403 or missing application | Check the user's Dify permissions, workspace and application type. Never substitute a shared administrator account. |
| Connection or certificate failure | Check DNS and TLS from the WebUI server. Review and rotate the public CA bundle, then rebuild the site file or update the backend environment and restart. Keep verification enabled. Dify's connection to tool providers has separate trust settings. |
| Stale hash, rejected page, invalid selector or unsupported graph | Start with a new overview, discard prior pages and inspect the indicated node and field. Reconcile against Studio. Use a targeted change or edit unsupported graphs directly in Dify. |
| `unknown`, timeout or lost result after creation | Look up the returned ID. Otherwise use `list_workflows`, `list_agents` or `list_api_tools` and inspect the latest matching item. Check Dify Studio before repeating any creation. |
| `partial`, `complete=false` or failed verification after saving | Read `get_workflow` or `get_agent`. Compare the graph, tasks, snapshots, tools, webhook configuration and model with the intended change. Stop execution until verified. Restore a known good version through Dify's own trusted UI if available. |
| API tool unverified, strict policy rejects the provider | Inspect the workspace catalog and source schema. Confirm the origin, path, operation, provider UUID and authentication. Update a pin only after review. Avoid duplicate registrations. |
| Webhook `previous_event` or delivery `unknown` | Stop testing. The initial poll can execute earlier data even if `delivery=not_sent`. Inspect the observed run ID or recent history in Studio. An acknowledged delivery alone cannot prove execution. |
| Stream stopped, result truncated, Preview unavailable | Follow the known run ID or `get_run_logs` cursor. Inspect detailed history in Dify. Standalone agent Preview has a separate history. Do not switch to a different execution path without a new decision. |

## Rotate, revoke or roll back

Changing the origin, workspace, tool ID or `WEBUI_SECRET_KEY` invalidates access to the prior connection. Disconnect and revoke sessions first. Follow the [key rotation procedure](security.md#respond-to-an-incident). A CA change alone does not revoke a Dify session. After suspected exposure, revoke sessions and rotate affected credentials in Dify even if the WebUI tool has already been removed.

Deleting a tool or user does not clean up this connector's SQLite records, old UserValves data or backups. Include cleanup in account removal and restore procedures. Do not reuse retired IDs or restore an old session database into service.

Rolling back Python leaves Dify resources in place. Disable access, inspect drafts, providers, run history and external side effects. Preserve needed dependencies before retiring a workspace provider. Use the trusted Dify administrator interface to revert supported changes or remove unwanted resources after review. Restore only reviewed connector code and retest permissions and sign-in before resuming.
