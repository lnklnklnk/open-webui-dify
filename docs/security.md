# Operating the connector safely

The connector runs Python **inside the Open WebUI server**. Someone who can change the tool, inspect that process or modify its dependencies can access credentials during sign-in. Only use a server, administrators, installed extensions and logging infrastructure you trust with a Dify password. If that trust is unavailable, leave the tool disabled.

For suspected exposure, follow the [private reporting instructions](../SECURITY.md).

## Before installation

1. Select a reviewed commit. Match the tool version, license and [compatibility notes](compatibility.md). Inspect the source and its dependency header before running the renderer or saving the tool. Use a disposable staging workspace first.
2. Verify the source checksums against the successful **Source and dependencies** check for that exact SHA when available. Run `python3 scripts/check_distribution.py` in a fresh checkout or extracted archive before creating a virtual environment or rendering. It checks filenames and the empty site configuration. Still review the actual contents.
3. Keep the installation private. The rendered file can contain a server address, workspace ID, internal CA, endpoint list and provider identifiers. Keep `build/`, environment files, certificates and session storage out of public repositories, issues, releases, images and CI artifacts.
4. Open WebUI can [install requirements from a tool header](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/plugin.py#L530-L561). Confirm HTTPX is already present in the supported host image. Disable automatic installation with `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=false` where appropriate. Apply dependency changes through the host's supported update process.
5. Grant users access to invoke the installed tool without permission to edit, upload or replace Python. Verify with a non-admin account. Start with `read` and grant `edit`, `run` and `register` only where needed. For groups with different permissions, deploy distinct private tool IDs with separate access grants. Enforce roles and workspace boundaries in Dify as well. People with access to the same Dify app can see each other's changes.

## Network and storage

Require HTTPS from the browser to WebUI, secure WebSockets (WSS) for interactive events and HTTPS from WebUI to Dify. Validate certificates on each connection. Limit outbound traffic from both servers to approved destinations. Review each API endpoint and provider before enabling it. An approved GET can still expose data. Use the strict tool controls described in the [installation guide](../README.md#install) and retain network restrictions.

Run **one WebUI worker on one replica**. The process coordinates confirmations and session renewal in memory. Configure `ENABLE_VALVE_ENCRYPTION=true` and a stable, private `WEBUI_SECRET_KEY` through your secret manager. Keep the key separate from data backups.

The [WebUI encryption helper](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/valves.py#L14-L43) seals the Dify session inside the user's encrypted tool settings. **Treat personal settings and the hidden `SESSION` value as secrets.** WebUI can return the encrypted value to the browser. Anyone with a copy may be able to reuse it on the same installation. Restrict access to settings, exports, the WebUI database and backups. Never transfer settings between users or tool IDs.

## Test sign-in and logging

Users enter `EMAIL` and `PASSWORD` only in the tool's personal **Valves** form. A masked password still reaches the WebUI server in the settings request. Never enter credentials in chat, tool arguments or a confirmation prompt. Sign-in runs synchronously and can delay other requests. Avoid concurrent settings changes during [session renewal](design.md#session-lifecycle).

1. Disable capture of request and response bodies, WebSocket frames, Socket.IO payloads (including HTTP polling), headers, cookies and webhook paths at the proxy, application, tracing, error reporting and APM layers. Disable session replay on the sign-in interface. Verify both WebUI and Dify.
2. Use a disposable staging account and unique synthetic markers for a failed password and a successful sign-in. Check that the form masks the password and that neither credential is saved. Exercise a read, a denied action and a disconnect. Repeat with a second account to verify isolation.
3. Check logs, traces, chat history and model requests for those markers, including their encoded forms. Perform the search privately. Record only the outcome, component and date. **Any match blocks rollout.** Remove captured data under the incident policy and repeat the checks after fixing the configuration.
4. Complete the [staging checks](verification.md#staging-checks). Treat returned descriptions and API documentation as untrusted text. Free text can contain sensitive data. Review the target, changes and data that will reach the model before confirming. Test runs can call external systems. Even polling a debug webhook can process an earlier event. Approving `start_workflow_test` explicitly shares a private debug URL with the chat and model provider. Use only a trusted sender. The 120-second limit applies to the connector reservation. Dify can continue accepting the same URL after it expires.

## Respond to an incident

Disable access to the affected tool and stop new work. Revoke affected sessions in Dify and rotate exposed credentials. Saving `DISCONNECT` in personal settings clears the local connection only. A request already in progress can still take effect. Check Dify for unexpected actions and preserve minimal, access-controlled incident evidence. Notify the affected users and [report privately](../SECURITY.md).

For a planned `WEBUI_SECRET_KEY` rotation, first inventory other WebUI data protected by the same key and follow the host's migration procedure. Pause tool use, revoke old Dify sessions, rotate the key and restart the worker. Old connector sessions cannot be opened with a different key. Have users reconnect, then check isolation and logging again. Review sessions and revoke stale access before restoring WebUI settings from backup.

## Dependency review

**Local check on 2026-12-20 for 3.0.0 under development.** The offline suite passed in three isolated environments on macOS ARM64.

| Environment | CPython | HTTPX | Pydantic | cryptography |
| --- | --- | --- | --- | --- |
| [Test lock](../requirements-dev.txt) | 3.11.11 and 3.12.7 | 0.29.0 | 2.14.4 | 51.0.1 |
| Host HTTPX and Pydantic versions | 3.12.7 | 0.28.1 | 2.13.4 | 51.0.1 |

`pip check` passed. `pip-audit` 2.10.1 reported no known vulnerabilities across 40 distinct packages in the test and [audit](../requirements-audit.txt) locks. A separate pip dry run verified that matching Linux x86-64 wheels were available for the CI jobs. A live WebUI server and the full host image remain unverified.

[Open WebUI 0.14.3](https://github.com/open-webui/open-webui/blob/v0.14.3/pyproject.toml#L9-L36) pins cryptography 48.0.1. Three package advisories apply to that version.

| Advisory | Affected interface | Fixed in |
| --- | --- | --- |
| [PYSEC-2026-3552](https://osv.dev/vulnerability/PYSEC-2026-3552) | PKCS7 decryption | 50.0.0 |
| [PYSEC-2026-3553](https://osv.dev/vulnerability/PYSEC-2026-3553) | X.509 certificate path verification | 49.0.0 |
| [PYSEC-2026-3554](https://osv.dev/vulnerability/PYSEC-2026-3554) | X.509 name constraints | 49.0.0 |

The connector uses WebUI's Fernet helper for sessions and Python's `ssl` context for HTTPS. The affected cryptography interfaces do not appear in these direct code paths. Other host components need an independent review. **Never install the test or scanner lock into WebUI.** Before rollout, scan the actual server image and record its digest, package versions, date and disposition of remaining findings. Prefer a supported host update. Recheck before release, on each host update and by 2027-01-20 if still evaluating this build.

## Reproduce the checks

Follow [Development](../README.md#development) for offline tests. In a separate environment, install and run the auditor against both complete locks. It queries public package advisory data by package name and version.

```sh
audit_env="$(mktemp -d)"
python3.12 -m venv "$audit_env"
"$audit_env/bin/python" -m pip install --only-binary=:all: --require-hashes -r requirements-audit.txt
"$audit_env/bin/python" -m pip check
"$audit_env/bin/python" -m pip_audit --strict --disable-pip --require-hashes -r requirements-dev.txt -r requirements-audit.txt
```

Keep the audit environment outside version control. To refresh dependencies, edit the corresponding `.in` file and rerun the `uv pip compile` command from the top of its lock with `--upgrade`. Review the changes, run both Python versions, repeat the audit and recheck host compatibility.

The [CI workflow](../.github/workflows/ci.yml) runs on pushes and pull requests with read-only repository access. It scans fetched history with Gitleaks and checks source contents, local links, dependencies, tests, schema snapshots and the example render. It publishes only source checksums in the job summary. Keep real credentials and staging systems out of these jobs.

Before a release, verify all checks on the release commit, require them in repository rules where available, and confirm a failing check prevents a merge. Test private reporting from a non-maintainer account once the repository is public. [Enable reporting separately](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/report-privately) if the form is missing. Run live staging separately on trusted code. Record the tested commit, dates and outcomes, verify the release archive and publish its own SHA-256 checksum with the release.
