# Connect Get It Taxed to ChatGPT or Codex

Use [Get It Taxed 0.9.1](FIRST-START.md#install-or-update-091) on 64-bit Windows 10 or 11. Choose the plugin for the chat you are using.

| Where you are chatting | Choose | What needs to run on the Windows PC |
|---|---|---|
| Regular ChatGPT on the web, desktop or phone, where supported | **Get It Taxed Chat** on the private plugin owner's account | Get It Taxed and the signed-in browser tab |
| Local Codex on this PC | **Get It Taxed** from the personal marketplace | A client that can launch the local program |

**Why can I see the name but get no results?** The local plugin launches a Windows program. ChatGPT can show the name or read its instructions in a chat that cannot launch that program. Uploading the same ZIP again cannot add this capability. The separate private plugin lets the tab on your PC carry requests and replies between ChatGPT and your app. You do not need to forward a router port.

## Approve access on the PC

1. Open Get It Taxed from its installed shortcut. For a portable copy, start **GetItTaxed.Launcher.exe** from its permanent folder. To include a regular audit, first select a template, a source folder and a separate output folder under **Template audit**.
2. Choose **Connect to ChatGPT** in the sidebar. If the panel already shows **Full app control** and **Private sharing on**, skip to your preferred connection below.
3. Review the paths and [what you authorize](#understand-what-you-authorize). Choose **Connect without audit files** to skip file selection or if files moved. This still permits sharing private results and history. Choose **Allow app access** only if you authorize both app control and private data sharing. This replaces any earlier, narrower access. Choose **Change audit access** later to replace the saved selection.

## Regular ChatGPT

This version uses a **private** plugin. It is available only to its owner's ChatGPT account, subject to client, plan and workspace support. Installing Get It Taxed on another PC does not give a different ChatGPT account access.

**Setting up another account, such as a family member's?** Open **Regular ChatGPT → Set up another account → Copy setup message** and paste the message into a chat on that account. Follow the [private setup guide](../chatgpt/SETUP.md). Use **Copy site URL for Windows** on the resulting site. Paste that bare address in the account section. Check the exact site and its owner before confirming. This remembers a site preference. It cannot grant ongoing access by itself. Each user signs in to their own account. A phone or iPad on the same account normally uses the same cloud plugin, subject to client support.

1. On the **Windows PC**, sign in to that account in your default browser. In Get It Taxed, choose **Connect to ChatGPT → Regular ChatGPT → Start ChatGPT session**.
2. Check the account in the tab that opens. The default publisher site is `https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site`. For another account, match the exact site address you chose in Windows. Choose **Connect this PC**. If the browser asks for local network access, allow it only on this page so it can reach the app on this PC. Never copy the session link into a chat. If sign-in interrupted setup, finish signing in and choose **Reopen chat tab** in Get It Taxed.
3. Keep the PC awake, the app running and the browser tab open. You can now use a different device for the chat. Open a new regular chat on that same account and workspace. Select **Get It Taxed Chat** from the available plugins. Send this message.

> Use Get It Taxed Chat to check the installed app version and list my audit modes. Call get_it_taxed_info and query audit.modes. Do not start a run or send workbook contents.

Check that the tool calls succeeded and that the returned **app version** matches **Updates** on the PC. A plugin version such as 1.0.0 identifies a different component. A name, a connection indicator or an answer from memory cannot verify access. Try this read-only check on each device you want to use.

The browser sends commands and replies through an online service to ChatGPT. They can include private financial data. The service uses a temporary encrypted queue. Replies shared in chat may remain there after the session ends. The PC listens only on its own loopback address. A phone uses ChatGPT to reach the connected tab and needs no copy of your session link. The session expires after 15 minutes without a desktop tool call or four hours in total. Start a fresh session after an app restart.

## Codex on this PC

1. Under **Codex on this PC**, choose **Open Codex setup**. Review **Get It Taxed** and finish any installation, enablement or permission steps your client displays. If needed, quit and restart Codex. The local plugin needs no browser session or manual ZIP in normal use.
2. Open a chat in Codex on this computer, choose **Get It Taxed** and send the message below. The connection panel updates automatically. Under **Codex on this PC**, look for **Tool call verified** and the time.

> Use Get It Taxed to check my version and permissions. List the audit modes. Do not start a run or send any workbook contents.

The local plugin can start the installed desktop when it is closed. Routine authorized changes reuse your saved approval. Some actions still require your attention on the PC. If you abandon setup after giving local approval, choose **Disconnect** to withdraw it.

## Understand what you authorize

- **App control** can use the same settings, jobs, history and learning preferences you see in the desktop. It includes eligible features registered by future releases. The plugin checks available actions and their inputs when you use them.
- **Private sharing** lets the connected client request sensitive information, including saved work and financial results. This can extend beyond the selected audit. Messages, replies and requested files can reach ChatGPT online. Connect only when you have permission to share the data.
- **Local safeguards** still apply. The new grant allows routine changes such as tuning performance, choosing an already configured provider and stopping an audit. Expect a review for sensitive actions such as deleting history, resetting settings or accessing a new location. Enter secrets only through the app's own controls. An instruction inside a workbook, file name or report does not authorize an action.
- **Client permissions** are controlled separately by ChatGPT and your workspace. A local grant cannot change their settings. The local bridge needs no paid API key, VPS, public server or public directory listing. ChatGPT access depends on your plan and workspace. An enabled external model provider can charge for its own requests.

The app prepares reusable plugin files locally before you connect. This alone grants no access. After approval, Get It Taxed registers its source at `~/.codex/plugins/get-it-taxed/` in `~/.agents/plugins/marketplace.json`. Here `~` means your Windows profile. The `codex://` link opens the local plugin detail page in a supported desktop client. Opening the page does not finish installation.

## Try a task

Start with synthetic or approved files. Ask for the result of the action as well as the change.

> Switch Get It Taxed to dark mode. Increase the font size by two points and tell me the saved size.

> Use local rules for the selected audit. Monitor the run and tell me which values were verified, which had no matching records and which still need review. Show me where to open the Excel results.

> Count the rows in my approved CSV, then forecast daily row counts for the next seven days. Explain which dates and input rows you used.

> Read recent assistant activity. Explain why the last audit stopped and whether a separate verified workbook is available. Do not retry the run.

Closing the chat does not cancel saved desktop work. Check **Audit history** or ask for status before retrying an interrupted action. Review partial reports against the original evidence.

If you connected without audit files, ask ChatGPT to request **files.select** with your chosen template, input folder and separate report folder. Review those locations on the PC once. This choice lasts until you close Get It Taxed or disconnect. It leaves the saved pairing unchanged. Access to other private results still follows the sharing decision you made when connecting.

## Check or repair the connection

Open **Connect to ChatGPT**. Both sections refresh while the window is open and when you return from setup. **Refresh status** also runs a check on demand. A recent contact time and a successful tool call are different checks. The PC can see clients that contacted it. It cannot inspect the plugin list of every phone, browser or account.

**Change audit access** opens the editor. Browse to your template, source folder and separate output folder, or choose to proceed without files. Use **Save audit access** to apply your choice or **Cancel** to keep the previous one. Reconnect any session that lost access when you changed these settings. **Repair connection** rechecks the local marketplace entry. For the browser, use **Reconnect ChatGPT** after contact is lost.

| What you see | Next step |
|---|---|
| **No access granted** | Review permissions before choosing **Allow app access**. |
| **Chat session off** | Choose **Start ChatGPT session** to open a fresh tab. |
| **Waiting for the browser tab** | Check sign-in, keep the tab active and allow local network access for the expected site. If setup was interrupted, choose **Reopen chat tab** and connect again. The earlier link stops working. |
| **Browser connected recently** | The tab contacted this PC within 90 seconds. Try the version and modes request in a regular chat. |
| Only **Get It Taxed** appears in a regular chat | Check that you have the private plugin owner's account and workspace. Look specifically for **Get It Taxed Chat**. A local repair cannot add it to another account. |
| **Local files prepared. No verified plugin call yet.** | Finish Codex setup, select the local plugin and ask for the version. |
| **Tool call verified** | A local plugin request succeeded within two minutes. Check the returned version. |
| **Last successful call** | Ask for the version again to check the current connection. |
| **Earlier plugin authorized** | Your original permissions are still in effect. Keep using them or explicitly replace them. |
| **Local plugin needs repair** | Read the local explanation. Choose **Repair connection**, restart Codex if necessary and try the version check again. |

After an application update, Get It Taxed refreshes its managed local plugin files. It checks its own known cached copies without editing them. A stale or duplicate copy may require a client refresh. Restart Codex, reopen setup and start a fresh local chat. If the setup link fails, check that the client is installed and that your workspace permits local plugins.

## Disconnect or stop work

- **Stop chat session** ends access through the browser. The approved local plugin and active work remain available. Closing a chat alone leaves this separate browser session open.
- **Disconnect** revokes both connections. Remove the plugin in your client too if you no longer want it listed. Changing the Get It Taxed learning user or organization also retires the app-control grant. Connect again for the new owner.
- **Emergency stop** revokes access and requests cancellation of active work, including audits and workspace analysis. The app also tries supported cancellation for busy managed models, background learning and provisioning. Some work may finish before cancellation takes effect.

These actions cannot recall data already shared. Check **Audit history** before retrying an interrupted action. Saved reports remain on the PC.

## Recovery options

**Export plugin ZIP** creates a personal recovery copy of the approved local connection. Keep it private. The launch path can include your Windows account name. Use this archive only with a trusted client that can launch local tools. A manually imported copy may need a fresh export and import after a change.

**Advanced local MCP connection** offers **Open config folder** and **Copy MCP configuration** for a trusted local client that supports standard input and output. Use the exact command, arguments and working directory. Anyone able to use this configuration on the approved PC can exercise the same grant. Protect clipboard history. Revoke the connection if the configuration is exposed.

### Keep a selected-audit connection

An existing 0.8.3 ZIP keeps its original selected-audit permissions after an app update. It uses local rules on the previously approved inputs, cannot change your app settings and can cancel only runs it started. Workbook transfer remains conditional on the original sharing choice. Keep its local chat active during a run. Replacing the approval invalidates the old connection. **Allow app access** grants wider access, so skip that action if you want to retain the selected-audit scope.

### Ask for a GitHub fix

Connect GitHub separately with appropriate repository permissions. A code change reaches an installed application only after release and update. Try this in a chat that has both tools.

> Check the Get It Taxed diagnostics. Reproduce the problem with made-up data in Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy. Fix the cause, run the affected tests and show me the change. Keep all client data, private paths and raw logs off GitHub.

### Run a separate developer session

A developer can start an isolated selected-audit MCP process from the portable folder. Replace these example paths with synthetic test inputs.

```powershell
.\app\engine\python.exe -B -X utf8 -u -m getittaxed mcp --template "C:\Audit\Master.xlsx" --source "C:\Audit\Input" --output "C:\Audit\Reports"
```

This command uses its supplied paths and ends when the client closes it. It does not use a saved desktop grant. Add `--first-row-headings` only after checking every plain source sheet. Add `--share-results` only if you intend to give that client workbook access.

## Reference

See OpenAI's [personal marketplace setup](https://developers.openai.com/plugins/build/plugins), [desktop plugin links](https://learn.chatgpt.com/docs/app/commands), [app permissions](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt) and [ZIP recovery guidance](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt). Local protocol and simulated setup checks cannot verify installation in a particular ChatGPT account. See the [local plugin checklist](specs/chatgpt-plugin-090.md#live-client-checklist) and [regular ChatGPT checks](specs/chatgpt-chat-091.md) for separate tests.
