# Verification and rollout

## Offline checks

Run the following command at the repository root in an environment with the development dependencies installed.

```sh
python3 -m unittest discover -s tests -v
```

The tests exercise the settings form, cookie expiry, rotation under overlapping calls, two separate users, connection failures, version conflicts, draft creation, agent editing, webhook listener delivery and streamed results. The HTTP transport is simulated. The installation tests compile and load the rendered Python file without importing it as a package.

## Staging checks

Use a private tool ID and a disposable Dify workspace. Keep the existing tool available during verification. The following actions create drafts and may consume model quota. Review the destination, account permissions and potential external effects first.

| Check | Expected observation |
| --- | --- |
| Connect a test account | The personal settings form accepts the credentials. Reopening it displays no password or tokens. |
| Check the workspace | A different active workspace blocks reads and writes until corrected. |
| Test isolation | Two users can connect independently. Disconnecting one leaves the other signed in. |
| Check renewal | After the renewal threshold, the next call succeeds without a password. Parallel calls share one rotation on the same worker. |
| Create a plain workflow | A Start to End draft returns the supplied test input. The debug history contains its run ID. |
| Edit concurrently | A save with an old hash fails, leaving the other editor's changes in place. |
| Create an agent | Its model and prompt match the editor. If standalone Preview is disabled, verify the explicit limitation. |
| Create an inline copy | The workflow node has an inline binding, a snapshot ID and the intended task. No roster agent was published. |
| Edit the same inline node | Change the task from static text to a reference to the webhook body. Copy the agent again at the same node ID. Read the draft and verify that the task and its input reference match the edit. |
| Test a webhook | One debug event reaches the actual webhook trigger. Verify the input, Agent v2 output and End result in Dify. |
| Test a roster link | Use a pre-existing, published agent. Reopen the graph and verify that the binding still references its ID after an edit. |
| Inspect the network | All management calls use the configured Console origin. Only the debug event uses the trigger path. No access token or console cookie is sent to the trigger. |

### Model acceptance check

Start a clean chat. Choose the model in Open WebUI and enable only this tool. Do not prescribe a Dify model, provide code, include an existing app ID or share credentials in the prompt.

> Build a Dify agent that summarizes an incoming alert, gives it a priority and explains its reasoning. Receive a JSON event by webhook, pass it to the agent and return the assessment. Try three fictional examples and keep everything in draft.

Check the saved graph in Dify. Verify that the entry node is a webhook and that the three debug runs used different payloads. A successful Start run does not establish that the webhook worked. Record context use, tool calls, errors and any manual intervention separately. Keep credentials, actual event payloads and private URLs out of this repository.

Check the meaning of the outputs as well as the run status. An Agent node can finish successfully while receiving only a static task. Confirm that each answer refers to the correct synthetic event. If the model repeatedly runs the same broken draft, stop the test and compare the requested and stored tasks before spending more model quota. Report any manual replay separately from model performance.

## Swagger acceptance check

Use an isolated workspace with two approved read-only API operations and synthetic data.

1. Read the API documentation from Open WebUI. Confirm that unapproved paths, authentication settings and write operations are absent.
2. Create two API providers. Check their server addresses, methods and path parameters in Dify. A successful registration does not establish runtime connectivity.
3. Attach both refs to one agent draft. Repeat the request and verify that the count stays at two.
4. Save an inline agent node. Read the workflow node composer and compare its enabled provider IDs and tool names with the original agent.
5. For a build-only request, verify the saved graph, draft status and empty run history. Do not send a webhook or trigger a preview.

## Mock SOC acceptance check

Verify that a default build has no generator. With the optional origin configured, generate both scenarios. Confirm that the event IDs match local delivery receipts and that no Dify run starts until the workflow tool is called. Check that the generated archive belongs to the event with mass file changes.

During an authorized test, compare the received webhook body with the event. Confirm that the known host is identified correctly, that evidence is requested only when an ID exists, and that both run IDs have node logs. Check for tool names and statuses without copying raw bodies or headers into the chat.

## Migration and rollback

Use distinct tool IDs for versions 1 and 2. A previous token or short session cannot be imported. Sign in once per user. Do not remove previous credentials automatically.

If staging fails, disable the new tool, clear its user connections and re-enable the previous version. A local disconnect does not revoke a remote session. Follow the Dify administrator's session policy for revocation. Check partially saved drafts in Dify before attempting the same operation again. No automated cleanup deletes or publishes applications.
