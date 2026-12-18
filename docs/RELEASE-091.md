# Get It Taxed 0.9.1 for Windows

**[Download GetItTaxed-0.9.1-Setup.exe](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.1/GetItTaxed-0.9.1-Setup.exe)** for 64-bit Windows 10 or 11. Keep **Automatic** selected for x64 or ARM64. If you already have the corrected 0.9.0, open **Updates → Check online** and choose **Download and install**. Finish active work first. Check the version after restart.

## Regular ChatGPT and Codex

The local **Get It Taxed** plugin starts a program on your PC. A chat may show its name and instructions even when it cannot start that program. Codex on this PC can keep using the local plugin.

Version 0.9.1 adds a separate connection for **Get It Taxed Chat**, a private plugin for its owner's ChatGPT account. Availability depends on your client, plan and workspace. A Windows update cannot install the private plugin for other accounts.

1. Sign in to the owner's account in the default browser on the Windows PC. Open **Connect to ChatGPT** in Get It Taxed.
2. If needed, review private sharing and choose **Allow app access**. You can select **Connect without audit files** to try a version check first. This still permits sharing of private results and history.
3. Under **Regular ChatGPT**, choose **Start ChatGPT session**. Check the account in the browser, choose **Connect this PC** and allow local network access for that page if asked. Keep the PC awake with the app and tab open.
4. On the same account, choose **Get It Taxed Chat** in a supported web, desktop or mobile chat. Ask it to **check the installed version and list the audit modes without starting a run**. Look for actual tool results. The browser connection alone cannot prove that the chat reached your PC.

Requests and replies can contain private information. The browser transfers them through a private online service to ChatGPT. Use this connection only for information you may share. Keep the session link private. **Stop chat session** ends browser access and leaves local Codex available. A session expires after 15 minutes without a desktop tool call or four hours in total.

[Setup, troubleshooting and emergency stop](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/LOCAL-ASSISTANT.md) · [Installation and recovery](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/FIRST-START.md)

## New in this Windows build

- **Connection status** refreshes automatically while the panel is open. The app shows local plugin setup, recent contact and successful tool use separately. A stopped or expired connection needs a new session.
- **Set up another account** offers a [private plugin setup message](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/chatgpt/SETUP.md). Copy the message to ChatGPT on that account. Paste only the new site's address into the Windows app. Eligible accounts can use their own plugin in supported ChatGPT and Codex clients. Keep the Windows PC and connected tab running even when chatting from an iPad or phone.
- **Repair connection** rechecks local registration. **Change audit access** opens a file and folder editor with Save and Cancel.
- Use **Back**, **Alt+Left** or your mouse Back button. The app keeps the previous page's draft and scroll position. The taskbar button can minimize and restore the app. If an old pin opens a separate icon, unpin it and pin the updated running app.
- Drag over display text and press **Ctrl+C** or choose **Copy**. Protected fields and button captions are excluded.

## Update and test scope

The 0.9.1 update uses the signed `stable-v3.json` feed. The previous feed keeps the corrected 0.9.0 transition for older clients. Upgrade checks use the corrected 0.9.0 portable ZIPs after verifying their hashes. Version 0.9.2 is a disposable upgrade and rollback trial only.

The patch checks cover app control, browser communication, Windows x64 and ARM64 packages, installers, optional learning packs and the signed updater. See the [release files and checksums](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.9.1) for the build evidence. The [earlier full test run](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/50048322291) covers its own 0.9.0 source. Signed-in client trials and independent checks against real financial records remain separate. Verify reports against the original records before using them.
