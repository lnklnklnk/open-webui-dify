# Verification and rollout

## Offline checks

Follow [Development](../README.md#development) to install the test dependencies. From the repository root, run the full suite offline with the same interpreter.

```sh
.venv/bin/python -m unittest discover -s tests -v
```

The tests exercise the personal `UserValves` form, encrypted session storage, cookie expiry, rotation under overlapping calls, two separate users, connection failures, version conflicts, draft creation, agent editing, webhook listener delivery and streamed results. The HTTP transport is simulated. The installation tests compile and load the rendered Python file without importing it as a package.

## Release archive checks

1. Extract the source archive from the [GitHub release](https://github.com/lnklnklnk/open-webui-dify/releases) into an empty directory. Check for `LICENSE`, `configure.py` and the unconfigured `_SITE = {}` template in `dify_workflows.py`. Reject archives containing a rendered `build/` directory, credentials or site certificates.
2. Check any published archive digest with `shasum -a 256 archive.zip` or `sha256sum archive.zip`. Separately compare the SHA-256 values of `configure.py`, `dify_workflows.py` and `LICENSE` with the successful CI summary for the exact commit. Before a tag exists, use a reviewed commit and mark release verification pending. Compare the tag with the tool's `version` header, [changelog](../CHANGELOG.md) and [compatibility matrix](compatibility.md). Run the [development commands](../README.md#development) from the extracted directory.
3. Use the [sample render command](../README.md#render-a-site-specific-file) with the example values. Check that the generated file retains the version and license. Use this file only for offline checks. Render a fresh copy with the staging site's settings before testing against Dify.

## Staging checks

Use a private tool ID and a disposable Dify workspace. Disable untrusted or vulnerable previous versions before testing. The following actions create drafts and may consume model quota. Review the destination, account permissions and potential external effects first.

| Check | Expected observation |
| --- | --- |
| Connect a test account | Save `EMAIL` and `PASSWORD` in personal **Valves**. Verify password masking, empty credential fields on reopening and a hidden `SESSION`. Check that sign-in requires no model call and credentials stay out of tool parameters and results. Run [log checks](security.md#test-sign-in-and-logging). |
| Check slow sign-in | Measure how long a delayed Console response blocks the form and affects a second user's read. Record timings and deployment versions without credentials. |
| Verify grants | A non-admin account can invoke only its allowed methods and cannot edit the Python. Denying a confirmation blocks the action. An old dialog cannot approve a changed draft. |
| Check the workspace | A different active workspace blocks reads and writes until corrected. |
| Test isolation | Two users can connect independently. Once calls finish, save `DISCONNECT` for one user. Only that user needs to sign in again. |
| Check renewal | After the renewal threshold, the next call succeeds without a password. Parallel calls share one rotation on the same worker. Other settings survive. Avoid saving the form while calls run. |
| Create a plain workflow | A Start to End draft returns the supplied test input. The debug history contains its run ID. |
| Edit concurrently | Use separate editors. Save only settings in Studio during a graph-only edit. Repeat for conversation and environment variables and a conflicting graph change. Verify both edits survive or there is a conflict. Restore the test fixture between trials. |
| Test versioned pages | Change a binding between pages. Reject the old cursor. Inspect one node, patch its title, and compare the remaining nodes, edges and protected values. |
| Test limits | Interrupt the client connection after a run starts. Inspect the ID without retrying. Verify history pagination and no duplicate execution. |
| Create an agent | Its model and prompt match the editor. If standalone Preview is disabled, verify the explicit limitation. |
| Create an inline copy | The workflow node has an inline binding, a snapshot ID and the intended task. No roster agent was published. |
| Edit the same inline node | Change the task from static text to a reference to the webhook body. Copy the agent again at the same node ID. Read the draft and verify that the task and its input reference match the edit. |
| Test a webhook | One debug event reaches the actual webhook trigger. Verify the input, Agent v2 output and End result in Dify. |
| Test a separate sender | Start a test and check it before sending. Verify `waiting` and no new run. Send one synthetic event through the external application. Check the same test, read logs by run ID and compare the sender's event ID with the webhook body in Studio. Verify only one new run and no publication. |
| Check listener isolation | A second user cannot check the first user's test. Replacing the webhook with Start or changing the approved draft must block further trigger polls. |
| Test a roster link | Use a pre-existing, published agent. Reopen the graph and verify that the binding still references its ID after an edit. |
| Inspect the network | All management calls use the configured Console origin. Only the debug event uses the trigger path. No access token or console cookie is sent to the trigger. |

### Model acceptance check

Start a clean chat. Choose the model in Open WebUI and enable only this tool. Do not prescribe a Dify model, provide code, include an existing app ID or share credentials in the prompt.

> Build a Dify agent that summarizes a support request, suggests a priority and explains the choice. Receive the request as JSON by webhook, pass it to the agent and return the assessment. Try three fictional requests and keep everything in draft.

Check the saved graph in Dify. Verify that the entry node is a webhook and that the three debug runs used different payloads. A successful Start run does not establish that the webhook worked. Record context use, tool calls, errors and any manual intervention separately. Keep credentials, actual event payloads and private URLs out of this repository.

Check the meaning of the outputs as well as the run status. An Agent node can finish successfully while receiving only a static task. Confirm that each answer refers to the correct synthetic event. If the model repeatedly runs the same broken draft, stop the test and compare the requested and stored tasks before spending more model quota. Report any manual replay separately from model performance.

## Swagger acceptance check

Use an isolated workspace with two approved read-only API operations and synthetic data.

1. Read the API documentation from Open WebUI. Confirm that unapproved paths, authentication settings and write operations are absent.
2. Create two API providers. Check their server addresses, methods and path parameters in Dify. A successful registration does not establish runtime connectivity.
3. Review both schemas, [pin each provider](design.md#swagger-import-and-agent-tools) and use strict mode. Verify an unapproved provider is rejected. Attach both refs to one agent draft. Repeat the request and verify that the count stays at two.
4. Save an inline agent node. Read the workflow node composer and compare its enabled provider IDs and tool names with the original agent.
5. For a build-only request, verify the saved graph, draft status and empty run history. Do not send a webhook or trigger a preview.

For a separate, authorized runtime check, send one synthetic webhook request that requires one of the two tools. Inspect the returned run ID with `get_run_logs`. Compare the webhook output fields, node statuses and recorded tool names and statuses with the same run in Dify. Confirm that an unused tool does not appear in `tool_activity` just because the agent has access to it. Verify the final answer against the test data without copying raw bodies, headers or tool arguments into the chat.

Confirm the network rules in a private staging environment. Test a controlled denied destination from WebUI and from Dify. Review outbound decisions without retaining headers, URLs or payloads. Change an approved provider schema after the prompt and check no execution occurs.

## Migration and rollback

Follow [Upgrade and recovery](recovery.md). For an in-place update from 2.x, keep the same tool ID, origin, workspace and `WEBUI_SECRET_KEY`. Verify that a valid personal connection still works and renews. Never import an old session or token.

If staging fails, disable the new tool and revoke affected sessions in Dify. Local disconnect only clears the stored connection. Inspect partially saved drafts, registered providers and run history before retrying. Restoring connector code leaves those resources in place. Resume only with a reviewed version that passes staging. Keep the vulnerable 2.3.0 pre-release disabled.

## Tool catalog

Check the [catalog snapshot](../tests/webui-0.14.3.json) with the [tagged WebUI conversion functions](https://github.com/open-webui/open-webui/blob/v0.14.3/backend/open_webui/utils/tools.py#L1213-L1463) on the full profile. [Offline tests](../tests/test_schemas.py) compare the supported parameter subset and individual profiles. To refresh after a reviewed interface change, call `get_tool_specs` on a full-profile tool instance inside the target WebUI test environment. Compare the resulting JSON, byte size and exposed arguments before updating the snapshot. Repeat the model acceptance test above with a clean chat and confirm the model selects the IDs returned by the discovery methods.
