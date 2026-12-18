# Regular ChatGPT access in 0.9.1

[User instructions](../LOCAL-ASSISTANT.md) · [Local plugin](chatgpt-plugin-090.md) · [Control permissions](control-amendments-090.md)

This contract adds an optional connection for the private **Get It Taxed Chat** plugin owner. The Windows application supplies the local endpoint. The signed-in browser page and its ChatGPT tools are deployed separately. Publishing the Windows installer cannot make the private plugin available to other accounts.

| ID | Required behavior | Evidence to inspect |
|---|---|---|
| R86 | Offer separate regular ChatGPT and local Codex paths. Keep existing grants scoped as issued. Starting a browser session requires explicit approval, full app control and private sharing. | `MainWindow.LocalAssistant.cs`, `MainWindow.Assistant.Integration.cs`, `test_chat_bridge` |
| R87 | Limit the PC endpoint to loopback, the expected page and the current session. Reject malformed, duplicate and concurrent requests. Keep session credentials out of the service queue, logs, status and tool responses. | `chat_bridge.py`, `test_chat_bridge`, private browser and service checks |
| R88 | Use the same six desktop tools, live registry and local approval checks as the approved local plugin. Isolate queued work by signed-in account and session. Collect a pending response by request ID without repeating a change. | `control_tools.py`, `control_service.py`, `test_control_catalog`, `test_chat_bridge`, private queue checks |
| R89 | Separate recent browser contact from successful tool use. Rotate access on reopening the tab. Stop browser access on expiry, grant loss, owner change or desktop shutdown. Disconnect both paths on request. Emergency stop additionally requests cancellation. | `service.py`, `test_chat_bridge`, installed desktop and signed-in checks below |

## Session boundaries

The [desktop requests](interfaces.md#091-regular-chatgpt) are local only. The desktop opens a single confirmed HTTPS origin. It defaults to `https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site`. A different account may select its own [private copy](../../chatgpt/SETUP.md). The app checks and pins the exact host for one session. Its URL fragment carries an ephemeral loopback port and random bearer secret. The browser removes the fragment and keeps that information in memory. Never paste the link in chat or send it to the queue. The PC endpoint accepts authenticated JSON requests only on `127.0.0.1` with that origin, the exact host and port, and no cookies. It has no public or LAN listener.

| POST path | Body | Purpose |
|---|---|---|
| `/v1/ping` | `{}` | Return only the installed version. Recent contact lasts 90 seconds. Pings do not extend the idle deadline. |
| `/v1/call` | `{id,name,arguments}` | Accept one UUID and one declared tool call. Return `{ok:true,result}` or `{ok:false,error}`. A duplicate UUID cannot execute a second time in that session. |
| `/v1/stop` | `{}` | End the browser session. Keep the saved local approval. |

The browser relays only the desktop tools `get_it_taxed_info`, `get_it_taxed_search`, `get_it_taxed_describe`, `get_it_taxed_query`, `get_it_taxed_execute` and `get_it_taxed_fragment`. Search and describe consult the live registry. The private service adds `get_it_taxed_connection` for availability and `get_it_taxed_reply` for a pending result. Neither helper establishes successful execution of a new desktop command.

The service must bind commands and replies to the signed-in account, browser session, request and direction. Keep payloads encrypted in the temporary queue. Reject expired work and remove replies on retrieval. Where a call timed out, inspect desktop activity before repeating a change. Service expiry cannot recall replies already shared in a chat.

The PC session expires after 15 minutes without a desktop tool call or four hours in total. Stopping access cannot undo prior actions. Keep the separate model network policy and signed update checks intact.

## Live client checks

1. Use a disposable profile and synthetic files. Record Windows build, native architecture, installed version, client type and outcome. Omit account identifiers, paths, links, tokens and financial content from public receipts.
2. Verify local Codex on the PC separately. Check that regular ChatGPT requires its own session. Sign in as the private plugin owner and connect the tab on the same PC. Confirm another account cannot retrieve this session's commands or replies.
3. In each available web, desktop and mobile client, select **Get It Taxed Chat**. Call `get_it_taxed_info` and query `audit.modes`. Compare with the running desktop. Change and restore a reversible preference, checking it on the PC. A plugin name, page load or ping alone cannot pass this check.
4. Reopen the tab. Confirm previous access fails. Stop the chat session and verify local Codex remains available. Check expiry, disconnect, emergency stop, interruption during a request and fresh approval after restart.
5. Record unavailable clients and pending trials separately. A simulated desktop interaction or local protocol test cannot establish signed-in client availability, account eligibility or the correctness of a financial result.

## Additional acceptance before release

The first build is a rehearsal. The release candidate must also cover the following user feedback.

- Track the local Codex plugin and regular ChatGPT separately. Show installation evidence, recent contact, actual successful use and loss of contact distinctly. Refresh while the panel is open and after returning from setup. Never infer a live chat from a cached folder.
- Let users repair a connection or change the allowed audit files in the same window and show the result.
- Add a visible Back action and a keyboard shortcut to the Windows workspace. Preserve update enforcement and pending work.
- Check normal taskbar minimize and restore. Support selecting and copying displayed text without making protected values public.
- Make connection setup account-specific. A different user needs their own eligible plugin connection and session. No shared user identity or reusable desktop password. Check support for ordinary ChatGPT conversations across browsers, phones, tablets, desktop and Codex subject to the client and account.
