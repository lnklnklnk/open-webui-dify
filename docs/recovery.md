# Upgrade and recovery

## Move from 2.x

1. Stop new calls. Review any earlier exposures with the [security policy](../SECURITY.md). In particular, retire the 2.3.0 pre-release. Check which users could read chat history, traces and model requests containing shortened results.
2. To keep valid 2.x connections, update the existing tool in place. Keep the **same tool ID, Dify origin, workspace UUID and `WEBUI_SECRET_KEY`**. WebUI retains each user's encrypted `UserValves`. Never copy a stored `SESSION`. If you suspect exposure, disable the old tool immediately, revoke the affected sessions in Dify and follow the [incident procedure](security.md#respond-to-an-incident).
3. Check permissions, network policy, encrypted storage, key management and log controls against the [operator guide](security.md). Review the new source and use the matching [installation path](../README.md#install) to rebuild the site file or replace the unrendered source. Begin with `read` and grant additional capabilities only after staging. Reopen chats after changing the tool or its schema.
4. Test with two accounts. Check that the selected workspace, visible objects and session ownership match. Replace any prompts relying on raw Dify hashes, whole-graph reads, automatic runs or old field names. Check the [method reference](methods.md).

There is no supported stable 2.x release. Do not reinstall a vulnerable version to recover a session.

## Move from a development build with separate storage

The connector no longer reads `DATA_DIR/dify-workflows/sessions.sqlite3`. Revoke sessions from that build in Dify and retire the file and backups under your data retention policy. Check for older personal settings under the same tool ID before resuming. Users without a valid connection sign in through personal **Valves**.

## Read the result before taking action

`sent` indicates an attempted Dify change or test, including a listener poll. Reads, session renewal and validation can involve HTTP or local state even when it is false. `verified` reports whether there was evidence of the outcome. A null value means no verification was applicable or performed. Check `code`, `phase`, any returned ID and `next_read` together.

| Symptom | Safest next step |
| --- | --- |
| Missing method, denied permission or cancelled confirmation | Check the installed profile, WebUI grants and Dify role. Re-save a changed catalog. An interactive chat is required for confirmation. Never put credentials or consent in a tool argument. |
| Missing personal form, unmasked password or slow sign-in | Stop entering credentials. Check the installed tool, WebUI version, HTTPS, valve encryption and Console response time. Test again with a disposable account. |
| Login failed, 401, expired or changed connection | Check the outcome of any attempted change. Select the pinned workspace in Dify. Wait for calls to finish, reopen personal **Valves**, enter `EMAIL` and `PASSWORD`, save and try a read. |
| 403 or missing application | Check the user's Dify permissions, workspace and application type. Never substitute a shared administrator account. |
| Connection or certificate failure | Check DNS and TLS from the WebUI server. Review and rotate the public CA bundle, then rebuild the site file or update the backend environment and restart. Keep verification enabled. Dify's connection to tool providers has separate trust settings. |
| Stale hash, rejected page, invalid selector or unsupported graph | Start with a new overview, discard prior pages and inspect the indicated node and field. Reconcile against Studio. Use a targeted change or edit unsupported graphs directly in Dify. |
| `unknown`, timeout or lost result after creation | Look up the returned ID. Otherwise use `list_workflows`, `list_agents` or `list_api_tools` and inspect the latest matching item. Check Dify Studio before repeating any creation. |
| `partial`, `complete=false` or failed verification after saving | Read `get_workflow` or `get_agent`. Compare the graph, tasks, snapshots, tools, webhook configuration and model with the intended change. Stop execution until verified. Restore a known good version through Dify's own trusted UI if available. |
| API tool unverified, strict policy rejects the provider | Inspect the workspace catalog and source schema. Confirm the origin, path, operation, provider UUID and authentication. Update a pin only after review. Avoid duplicate registrations. |
| Webhook `previous_event` or delivery `unknown` | Stop testing. The initial poll can execute earlier data even if `delivery=not_sent`. Inspect the observed run ID or recent history in Studio. An acknowledged delivery alone cannot prove execution. |
| Stream stopped, result truncated, Preview unavailable | Follow the known run ID or `get_run_logs` cursor. Inspect detailed history in Dify. Standalone agent Preview has a separate history. Do not switch to a different execution path without a new decision. |

## Rotate, revoke or roll back

Changing the origin, workspace, tool ID or `WEBUI_SECRET_KEY` requires a fresh sign-in. First stop calls, wait for renewals to finish, save `DISCONNECT` in personal **Valves** and revoke the session in Dify. Follow the [key rotation procedure](security.md#respond-to-an-incident). A CA change alone does not revoke a Dify session. After suspected exposure, revoke sessions and rotate affected credentials in Dify even if the WebUI tool has already been removed.

Check for retained personal settings and backups when deleting a tool or user. Include revocation and cleanup in account removal and restore procedures. Do not reuse retired IDs.

Rolling back Python leaves Dify resources in place. Disable access, inspect drafts, providers, run history and external side effects. Preserve needed dependencies before retiring a workspace provider. Use the trusted Dify administrator interface to revert supported changes or remove unwanted resources after review. Restore only reviewed connector code and retest permissions and sign-in before resuming.
