# Changelog

## 3.0.0 · Unreleased

### Breaking changes

- Target Open WebUI 0.14.3 for interactive approvals. Personal sign-in and encrypted session storage remain in WebUI UserValves. See [upgrade and recovery](docs/recovery.md).
- Default to read access. Enable editing, execution and shared provider registration separately. Sensitive reads and actions need human confirmation.
- Use the returned draft version for paginated reads and edits. Switch single-node changes to `patch_workflow`. Review graph changes and verify agent copies before execution.
- Check `code`, `sent`, `verified` and the run ID before retrying. Detailed content now requires opt-in. The [reference](docs/methods.md) documents new limits and fields.

### Added

- Start a webhook test with `start_workflow_test`, let an external application send one event and follow it with `check_workflow_test`. The user must approve sharing the debug URL.
- Strict provider checks, bounded streaming, session change checks and webhook listener coordination.
- CI for both Python versions, locked test dependencies, secret checks and [reporting guidance](SECURITY.md).

### Security

- Mask sensitive fields, known session values and recognized credentials before shortening workflow outputs, agent validation results, stream errors and run history. Preview lengths now describe the redacted JSON.
- Reassemble streamed agent replies before masking so a token split between events cannot leak through the preview boundary. Replies over 65,536 characters are omitted.
- Replace the v2.3.0 tool in Open WebUI. For a site-specific installation, regenerate the file with the updated template and your existing site settings.

## [2.3.0](https://github.com/lnklnklnk/open-webui-dify/releases/tag/v2.3.0) · 2026-12-20

First tagged pre-release. Changes below are relative to the previous untagged 2.0.1 snapshot.

### Added

- Inspect approved OpenAPI 3 GET operations and register one unauthenticated operation per Dify API provider. Import requires administrator-configured `--allow-get` routes.
- List workspace API tools, attach them to standalone agents and preserve supported tool bindings when copying an agent into a workflow.
- Inspect webhook output field names and Agent v2 tool activity with `get_run_logs`. The connector reads recorded calls from persisted action logs and flags truncated tool lists.
- Include the [MIT license](LICENSE) in both the template and rendered Python tool.

### Installation and limits

- [Choose a single-file installation method](README.md#install). Existing installations can keep using the unrendered file with server environment variables. Rebuild any site-specific copy from this release.
- The connector exposes 20 operations. Creating an API provider changes the shared workspace immediately. Running a draft can make real external calls.
- Use synthetic data only. Shortening a large result can expose sensitive values to the chat model. Live Open WebUI and Dify integration remains unverified. Review the [compatibility matrix](docs/compatibility.md) and [staging checks](docs/verification.md#staging-checks).

## 2.0.1 · 2026-12-19

The [untagged baseline](https://github.com/lnklnklnk/open-webui-dify/tree/95b2b32a72f7e3d4541db8bb103bc4476f3d8d00) supported personal Console sessions, workflow draft editing, Agent v2 and webhook debugging. It preserved the requested inline agent task when Dify returned an older task during a save.
