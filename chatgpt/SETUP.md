# Get It Taxed Chat on a new account

Already have **Get It Taxed Chat** in Plugins → Personal? Open that plugin's site and copy its site URL. Skip to **Connect your PC**. The older **Get It Taxed** plugin on your PC remains available for local Codex sessions.

## First use on a different account

Sign in with the account that will use the PC. In ChatGPT, send the following message once.

> Create my private Get It Taxed Chat plugin from https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/tree/main/chatgpt. Follow SETUP.md, verify its connection and give me its Site URL.

The person who signs in owns this copy. Their account needs access to plugin creation, hosting and installation. Each personal account gets a separate service, database, encryption key and plugin. An organization can instead grant its members access to the site, connected app and plugin, subject to its own policy. Sessions and replies remain separate for each signed-in user. The Windows installer cannot silently install a cloud plugin in another account. This is separate from listing a plugin in the public directory.

## Connect your PC

1. Install Get It Taxed 0.9.2 and open **Connections**. Review access. You can connect without audit files.
2. For another account, open its private site and choose **Copy site URL for Windows**. In the app, choose the account option and paste the bare HTTPS site address. A site you authorize can control this app and receive sensitive results.
3. Choose **Connect ChatGPT**, check your email in the app and choose **Connect this account**. Leave the tray option on to keep the app available when its window is closed. Keep your PC awake and online.
4. Choose **Get It Taxed Chat** in a supported chat on that account. Ask it to **check my live app version and list my audit modes without making changes**. Verify the app version matches. Try each client you use. The private site itself does not need to stay open in Chrome.
5. You can pause, resume or disconnect in Windows. See the [complete guide](../docs/LOCAL-ASSISTANT.md) for private sharing, local Codex, emergency stop, WebView2 and temporary browser sign-in.

## Updating an existing private copy

Keep the same private audience, Site identity, database, server secret and installed plugin. For a copy based on 0.9.1, update the application files listed in `apply_template.py` including the new `app/desktop` directory. Preserve the starter’s identity helper, route integration and deployment settings. No new database migration is needed for 0.9.2. Type-check and test before deploying privately. A Windows update cannot change another person’s private Site.

## Setup instructions for the assistant creating a private copy

Use the signed-in user's supported private Site and plugin creation flow. Do not copy a different person's private service, secret, project ID or session. Reuse an existing installation when available. Create no duplicate app or plugin for the same Site.

1. Prepare a **new owner-private** Vinext Worker starter named **Get It Taxed Chat**, with slug `get-it-taxed-chat` or that slug followed by a hyphen and digits if necessary. Use the allocated project ID. The generated hostname must match the Windows validation in [chat_bridge.py](../engine/getittaxed/chat_bridge.py). Keep access private.
2. Read and review this directory. Run `python3 chatgpt/apply_template.py /absolute/path/to/the/new/starter` from the repository. This copies only application code, keeps the starter's authentication and routing, and adds D1 and MCP. If starter conventions have changed, integrate the same files manually into a new starter. Keep the home page, GET /desktop, POST /mcp and POST /api/link.
3. Set a fresh server-only **secret** named `ENVELOPE_KEY` to standard base64 of 32 cryptographically random bytes. Generate it in memory and pass it directly to the host's secret storage. Never print it, save it in source, expose it to browser code or ask for it in chat. Preserve the existing key on subsequent updates.
4. Install the starter's dependencies. Generate a schema migration with `npm run db:generate` and compare it with the SQL fixture here. Type-check and build. Run `node --test chatgpt/relay.test.mjs` from the repository with Node 24. With dependencies from engine/requirements.txt installed, set `GET_IT_TAXED_SOURCE` to the repository root to include the synthetic desktop exercise.
5. Publish the new private Site with MCP enabled. Confirm the deployment URL and the Site-generated plugin. Use the normal install or connect control if needed. Test `get_it_taxed_connection` in a fresh chat. A reply with `linked: false` means the service answered and a PC still needs pairing. Never mark a PC connected based only on install status. Return the bare site address and PC instructions above. If the account lacks this feature, explain the restriction instead of reusing another account.

The SQL fixture is used only by local tests. The hosted database is created from generated schema migrations. Cloud tests use a temporary SQLite database and synthetic data. They cannot establish availability in every ChatGPT client.
