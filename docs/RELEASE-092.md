# Get It Taxed 0.9.2 for Windows

**[Download GetItTaxed-0.9.2-Setup.exe](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.2/GetItTaxed-0.9.2-Setup.exe)** for 64-bit Windows 10 or 11. Leave the installer on **Automatic** for x64 or ARM64.

If you have 0.9.1 or the corrected 0.9.0, finish any active work and open **Updates → Check online → Download and install**. Check **Updates** for 0.9.2 after restart. For an older launcher, back up your data and use the installer.

## Connect once on this PC

1. Open **Connections**. If needed, review the permission to control the app and share private results. **Connect without audit files** lets you try a version check first. Private sharing can include past results.
2. Select **Connect ChatGPT**. Check the account in the app and choose **Connect this account**. Use the same account that owns **Get It Taxed Chat**. Leave **Keep running in the system tray** on to keep the app available after closing its window.
3. Close Chrome. Keep the PC awake and online. In a supported ChatGPT chat on that account, select **Get It Taxed Chat** and ask it to check the live desktop version and list audit modes without making changes. Look for an actual tool result and the version 0.9.2.

The Windows app remembers your approval. The previous 15-minute idle, four-hour total and request-count cutoffs are gone. Open **Connection preferences** for optional time limits, automatic reconnection and Windows startup. Use **Pause** to suspend requests, **Resume** to continue, or **Disconnect ChatGPT** to remove access. **Exit** in the tray quits the app. If Windows blocks the tray icon, closing keeps the app on the taskbar. Choose **Connection preferences → Exit app** to quit.

## What changed

- ChatGPT and local Codex have separate status and tool-call evidence on one page. Connection checks, repair, changing audit access and advanced setup are available there.
- The private connection runs inside Get It Taxed using Microsoft Edge WebView2. The PC listener uses Windows loopback only. A private online service still transfers requests and replies. The service encrypts queued messages. ChatGPT may retain conversation content.
- Local Codex can keep using **Get It Taxed**. Other accounts need their own [private plugin setup](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/chatgpt/SETUP.md). Availability depends on account, client and workspace. A provider can require sign-in again. If embedded login is unavailable, the optional temporary browser session requires its tab to stay open.
- Active desktop tasks can continue in the background. ChatGPT needs to send a request to start a new task. Check activity before repeating a change after an interruption.

## Verification scope

The update uses the signed stable-v3 feed. Older clients retain their migration path. The release checks cover policy transitions, synthetic desktop tools, encrypted request delivery, native Windows packages, installer selection, previous-version upgrades and rollback. The disposable 0.9.3 test packages are for rollback checks only. These tests cannot verify every Windows build, every signed-in client or private financial results.

[Details and troubleshooting](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/LOCAL-ASSISTANT.md) · [Requirements and test scope](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/specs/connections-092.md) · [Installation and recovery](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/FIRST-START.md)
