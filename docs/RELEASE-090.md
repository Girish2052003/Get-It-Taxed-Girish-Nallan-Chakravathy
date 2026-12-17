# Get It Taxed 0.9.0 for Windows

**[Download the corrected Windows 10 and 11 installer](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.0/GetItTaxed-0.9.0-Windows-10-11-Setup.exe)**. Finish any audit, back up your work, close the app and leave processor selection on **Automatic**. The [standard installer](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.0/GetItTaxed-0.9.0-Setup.exe) has the same contents. Use the Windows 10 and 11 link if you previously downloaded the original file.

The first installer rejected Windows 10 and early Windows 11 builds. The correction keeps version 0.9.0. Run the new installer even if the app already reports 0.9.0, because the updater accepts only a newer version.

The installer accepts 64-bit Windows 10 from build 10240 and Windows 11 on x64 and ARM64. All editions use the same checks, including Home, Pro and Pro N. The tests cover selected systems. [Microsoft’s .NET support](https://learn.microsoft.com/en-us/dotnet/core/install/windows#supported-versions) and optional services may be limited on older builds.

## If an upgrade returns to 0.8.3

Finish your work, back up your data and close Get It Taxed. Run the [corrected installer](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.0/GetItTaxed-0.9.0-Windows-10-11-Setup.exe) in your existing program folder. The 0.8.3 in-app updater keeps the old launcher. The installer replaces it so progress stays visible while the main window closes and the updated app starts. Start Get It Taxed from the Start menu and check **Updates** for 0.9.0. If an old shortcut still opens 0.8.3, follow the [recovery steps](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/FIRST-START.md#if-the-app-returns-to-083).

## Required updates after setup

The app checks the signed publisher list at startup and while running. **Updates → Check online** checks it immediately. When a newer signed release is required, your active work can finish first. **Update required** shows the current and new versions. Save your changes and choose **Download and install** once. The app shows the current step and percentage, verifies the files, backs up local data and restarts without a second confirmation.

You can work offline if the app has no verified notice of a newer release. A verified requirement survives a restart and an internet outage. Reconnect to finish the update. A failed startup restores the previous program and requires an explicit retry.

## What changes

- **Connect to ChatGPT** registers the personal plugin on this PC after you authorize app control and private data sharing. Finish setup in ChatGPT Desktop. You may need to restart it or approve installation. Normal setup needs no ZIP. Earlier connections keep their original permissions. See the [connection guide](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/LOCAL-ASSISTANT.md).
- **Connect without audit files** works even if a saved template moved. Request a temporary file set later, inspect plugin cache warnings and repair the approved source without a ZIP.
- **App control** shares desktop settings and jobs. Try changing the theme, inspecting available resources or using your existing audit modes. Routine authorized changes reuse your local approval. Sensitive actions and ChatGPT's own checks can still require confirmation.
- **Connection management** shows recent tool use and provides repair, private ZIP export, advanced MCP setup and disconnection. Emergency stop also requests cancellation of active work. Verify job status before restarting an interrupted task.
- **Reports** include more information about quantity filters and additional choices for calculations involving returns. Review the unit of comparison, signs, stock date and rounding before accepting a rule. The app keeps unsupported or missing results visible.
- **Learning** reuses a database connection while saving a batch of feedback. Each record keeps its own checks and transaction. This reduces repeated disk work after an audit.
- **Desktop activity** distinguishes pending work from finished audits. The interface refreshes after assistant changes and protects edits in progress.

Paid providers can still charge for their own requests. Local rules require no paid AI provider.

Application updates refresh the managed local plugin. A cached client may need a restart or reconnection. ChatGPT availability depends on the client, account and workspace. Local integration needs no paid API or public host. The [plugin acceptance criteria](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.9.0/docs/specs/chatgpt-plugin-090.md) distinguish installed tests from a live ChatGPT Desktop trial.

## Signed packages and outstanding checks

Use the [release files and checksums](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.9.0) for the corrected build. Match the filename and SHA-256 before installing. The app checks signed update packages against the publisher key. This signature covers the application update. Windows installer certification is a separate check.

**Independent financial reconciliation for the same period and signed-in ChatGPT Desktop trials on x64 and ARM64 remain open.** Check each report against the original records before using it.
