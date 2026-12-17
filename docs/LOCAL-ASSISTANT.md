# Connect Get It Taxed to ChatGPT Desktop

Use the [corrected 0.9.0 installer](FIRST-START.md#install-or-update-090) for 64-bit Windows 10 or 11 on x64 or ARM64. ChatGPT Desktop has its own Windows requirements. Install it on the same PC if supported and use an account and workspace that allow local plugins. **Normal setup uses the personal marketplace. You do not need to handle a ZIP.**

## Connect once on this PC

1. Open Get It Taxed from its installed shortcut. For a portable copy, start **GetItTaxed.Launcher.exe** from its permanent folder. To include a regular audit, first select a template, one source folder and a separate output folder under **Template audit**. Choose **Connect without audit files** to skip this step. If a location no longer works, setup leaves the whole file selection out and warns you. Choose **Change audit access** later to replace the saved selection.
2. Choose **Connect to ChatGPT** in the sidebar or under **Template audit**. Read **What you allow** and check any paths shown. Choose **Connect to ChatGPT** in the panel only if you authorize full supported app control **and** private data sharing. If you already have narrower access, this replaces it.
3. Allow Windows to open the desktop plugin setup. Review the **Get It Taxed** plugin and complete any installation, enablement or permission steps that ChatGPT shows. If it does not appear, quit and restart ChatGPT Desktop, then choose **Open plugin setup** in Get It Taxed.
4. In a local chat on this PC, select Get It Taxed and send the first message below. Return to the connection panel and choose **Refresh status**. Look for **Recent plugin call verified** and the expected version.

> Use Get It Taxed to check my version and permissions. List the audit modes. Do not start a run or send any workbook contents.

The connection can start the installed desktop when it is closed. After setup, ordinary authorized work uses your saved approval. Some actions still require your attention on the PC. If you abandon setup after giving local approval, choose **Disconnect** to withdraw it even if ChatGPT never opened.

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

Closing the chat does not cancel saved desktop work. Check **History** or ask for status before retrying an interrupted action. Review partial reports against the original evidence.

If you connected without audit files, ask ChatGPT to request **files.select** with your chosen template, input folder and separate report folder. Review those locations on the PC once. This choice lasts until you close Get It Taxed or disconnect. It leaves the saved pairing unchanged. Access to other private results still follows the sharing decision you made when connecting.

## Check or repair the connection

Open **Connect to ChatGPT** and choose **Refresh status**. A successful tool request establishes local use. It cannot identify the ChatGPT account or prove that an audit finished.

| What the panel says | What to do |
|---|---|
| **No access granted** | No local grant is active. Connect only if you want to authorize access. |
| **Ready for the first plugin call** | The local setup is prepared. Finish client installation, select the plugin and ask for the version. |
| **Recent plugin call verified** | A tool request succeeded within the last two minutes. Check the last successful call and version. |
| **Previously used on this PC** | The last successful request is older. Ask for the version again to check the connection. |
| **Earlier plugin authorized** | Your original permissions are still in effect. Keep using them or explicitly replace them with the new grant. |
| **Connection needs repair** | Read the local explanation. Choose **Repair connection**, restart ChatGPT Desktop if necessary and try the version check again. |

After an application update, Get It Taxed refreshes its managed plugin files. It checks its own known cached copies without editing them. A warning about a stale or duplicate copy means the host may need to refresh it. A client may still hold an older copy. Restart ChatGPT Desktop, reopen setup and start a fresh local chat. If there is no link handler, check that the desktop client is installed and that your workspace permits local plugins. Repair can restore app-managed files. It cannot change a workspace policy or grant withdrawn access.

## Disconnect or stop work

- **Disconnect** revokes further use of the local connection. Remove the plugin in ChatGPT too if you no longer want it listed. Changing the Get It Taxed learning user or organization also retires the app-control grant. Connect again for the new owner.
- **Emergency stop** revokes access and requests cancellation of active work, including audits and workspace analysis. The app also tries supported cancellation for busy managed models, background learning and provisioning. Check job status before starting over. Some work may finish before cancellation takes effect.
- Neither action recalls data already shared. Saved reports remain available on the PC.

## Recovery options

**Export plugin ZIP** creates a personal recovery copy of the approved connection. Keep it private. The launch path can include your Windows account name. On [ChatGPT web](https://chatgpt.com), use **Plugins → Add ZIP file** if available. Use the same account and workspace in the desktop client. A manually imported copy may need a fresh export and import after a change.

**Advanced MCP connection** offers **Open config folder** and **Copy MCP configuration** for a trusted local client that supports standard input and output. Use the exact command, arguments and working directory. Anyone able to use this configuration on the approved PC can exercise the same grant. Protect clipboard history. Revoke the connection if the configuration is exposed.

### Keep a selected-audit connection

An existing 0.8.3 ZIP keeps its original selected-audit permissions after an app update. It uses local rules on the previously approved inputs, cannot change your app settings and can cancel only runs it started. Workbook transfer remains conditional on the original sharing choice. Keep its local chat active during a run. Replacing the approval invalidates the old connection. **Connect to ChatGPT** grants wider access, so skip that action if you want to retain the selected-audit scope.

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

See OpenAI's [personal marketplace setup](https://developers.openai.com/plugins/build/plugins), [desktop plugin links](https://learn.chatgpt.com/docs/app/commands), [app permissions](https://help.openai.com/en/articles/20001495-managing-app-permissions-in-chatgpt) and [ZIP recovery guidance](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt). Local protocol and simulated setup checks cannot verify installation in a particular ChatGPT account. The [acceptance checklist](specs/chatgpt-plugin-090.md#live-client-checklist) explains how to verify it on each target.
