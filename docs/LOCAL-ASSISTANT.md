# Use Get It Taxed from ChatGPT Desktop

The local assistant is included in Get It Taxed for Windows starting with 0.8.3.

## Connect once on this computer

1. Open Get It Taxed from its Windows shortcut. For a portable copy, start **GetItTaxed.Launcher.exe** from a permanent folder. Moving the app later can break the plugin.
2. Open **Template audit**. Choose the master template, one source folder and a separate output folder. Keep the saved plan and extra folder boxes empty. The app searches inside the source folder.
3. Choose **Connect a local assistant**. Check the three paths. Select **Row 1 has column names** only if it is true for every ordinary source sheet.
4. Leave **Allow the assistant to read generated Excel workbooks** off for private audits. You can still ask for progress, issue counts and the location of the results in your chosen output folder.
5. Choose **Approve and create plugin ZIP** and confirm. Use **Open ZIP folder**. Pick the exact filename shown in the app. Older ZIPs stop working when you replace access.
6. In [ChatGPT on the web](https://chatgpt.com), open **Plugins → Add ZIP file** and choose that ZIP if your account permits it. Use the same account and workspace in the **ChatGPT desktop app** on this PC. Select the plugin in a local chat.
7. Try the first message below. If you see a different app version or the wrong access setting, revoke access in Get It Taxed and repeat these steps.

> Ask Get It Taxed which version is running and whether sharing is off. Do not start a run yet.

> Run my selected audit. Tell me how many values were checked and saved. Show me where to open Excel and list any gaps separately.

> Explain the last matching desktop audit. If AI paused, tell me whether there is a separate local result.

The web upload saves the plugin to your account. Local tools run in the desktop app. Your plan and workspace control whether ZIP import and local tools are available. See [OpenAI's plugin help](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt). A personal ZIP is private to your setup. It is not a listing in the public directory.

## What stays on this PC

- Get It Taxed starts a local MCP process when the client needs it. Communication uses standard input and output. You do not need a public server, an open network port or an AI provider key for the audit engine.
- ChatGPT itself can use the internet. Messages and tool replies can reach ChatGPT. By default the plugin provides counts, status, issue categories and generated file references. Never paste private workbooks, logs or credentials into a chat.
- The ZIP contains a local launch path and a connection ID. That path can include your Windows account name. Keep the ZIP private. The chosen client paths and settings are stored separately on the PC.
- The plugin runs **local rules** on the approved inputs. It uses the current files when you start a run, so keep unrelated files out of the selected folder. It cannot change your app settings, choose arbitrary paths, call a paid model or edit the original workbook. It can stop only the runs it starts. Keep the local chat active while a run is in progress.
- Results stay under the selected output folder in a new GetItTaxed-… folder. Open **Results** inside the run folder. **Details** contains the evidence. A review list means no verified values were available to deliver.
- If you enable workbook reading, your MCP client can request generated Excel files from the current session, including template contents and sensitive figures. A client must support assembling the returned chunks to transfer a whole file. For routine work, open the workbook locally.
- To disconnect, choose **Template audit → Connect a local assistant → Revoke access**. This invalidates the connection and stops plugin work. Remove the plugin in ChatGPT too. Already transferred data and saved reports are unaffected.

## Ask for a GitHub fix

Connect GitHub separately and select a workspace with access to the project. Give it write access only if you want it to make changes. Try this in a chat that has both tools.

> Check the Get It Taxed diagnostics. Reproduce the problem with made-up data in Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy. Fix the cause, run the affected tests and show me the change. Keep all client data and logs off GitHub.

The local tool exposes limited diagnostics for this session and the most recent matching desktop run among the last 30 saved records. Some errors need more context. The coding tool must have its own repository permissions to write a change. A commit alone does not install an update on this PC.

## Use another MCP client

Use a client that supports local stdio servers. Copy the server entry from the generated ZIP's mcp.json into the trusted client's local configuration. The client must use the exact command, arguments and working directory. Replacing or revoking the approval invalidates this entry too.

Developers can also start the installed engine directly. Example for PowerShell from the portable folder, with sample paths you must replace.

```powershell
.\app\engine\python.exe -B -X utf8 -u -m getittaxed mcp --template "C:\Audit\Master.xlsx" --source "C:\Audit\Input" --output "C:\Audit\Reports"
```

This separate developer command uses the folders supplied on the command line. It needs no saved desktop approval and ends when the client closes it. Add `--first-row-headings` only after checking every plain source sheet. Add `--share-results` only if you intend to give the client workbook access. Use the revocable ZIP for everyday use.
