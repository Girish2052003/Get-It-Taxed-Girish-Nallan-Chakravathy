# Automatic desktop updates for 0.9.0

This contract implements [R50 and R51](requirements.md) and supersedes the earlier optional checking, download and activation policy.

## Eligibility and reach

- Ship x64 and ARM64 for all editions of 64-bit Windows 10 from build 10240 and Windows 11. Preserve prior release evidence. No new builds go to discontinued platforms or legacy feeds.
- Migrate once using the corrected 0.9.0 installer. An earlier installation of the same version needs this installer for the correction. A feed cannot retrofit automatic installation into earlier clients. No wake service or scheduled task runs while the app is closed.
- The installed desktop requests maintenance when it connects, then approximately every 15 minutes. A failed transfer retries after approximately one minute while the app is running. Installation probes must never poll a live feed.

## Trust and data

- Only the built-in HTTPS stable-v3 feed and the installed publisher public key can authorize automatic installation. No credentials, audit content, profiles, paths or prompts go to this feed. The host can observe ordinary network metadata.
- Preserve model networking and consent, optional model downloads, user-selected manual update sources and historical settings independently. No assistant call can supply a source, key, version or path to automatic maintenance.
- Require a strictly newer signed release for the installed payload architecture. Verify both signatures, exact package hash, members and file hashes, private runtime, processor type, launcher protocol and continuity of the bundled publisher key. A transfer may resume only for the same signed identity. Check the cached archive again before staging.

## Restart and recovery

1. Notify the user to save changes at least a minute before automatic restart. Wait for in-progress application work and audit ownership to end. Block new work during staging, stop the learning controller and resume it if staging fails.
2. Back up application data using the existing updater and preserve the previous program. Write a launcher journal only after verification. A separate local plugin running an isolated audit defers activation. Idle MCP readers exit cooperatively when the journal appears, even with an open client pipe. The launcher waits for live owners without terminating client processes.
3. Restart through the independent installed launcher. Verify staged files before the directory swap, run the installed startup probe and restore the previous program on failure. Recover an interrupted transaction at next launch. Record the attempted version beside the launcher so a rollback or failed activation cannot cause a repeated restart loop. A newer signed version can proceed automatically. Manual retry and rollback retain their existing confirmation rules.

## Verification

- `engine/tests/test_automatic_updates.py` exercises both payloads with ephemeral publisher keys, simulated HTTPS, tampering, retry and rollback, private audit leases, and a real subprocess holding an open client pipe.
- `engine/tests/test_update_download_recovery.py` and `engine/tests/test_updates_release.py` cover resumed downloads, file validation, staging and preservation.
- The installed WPF integration test checks locked update controls, suppression of live checks during probes and the restart guard for a completed audit that still owns files.
- `scripts/verify_windows_update.py` must run on each supported Windows target. It keeps an installed plugin open while preparing a signed synthetic stage and verifies launcher activation, rollback and recovery. Source or cross-build results alone cannot satisfy this gate.
