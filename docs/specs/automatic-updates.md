# Required desktop updates for 0.9.0

This contract implements [R50 and R51](requirements.md). It supersedes the earlier optional checking, download and activation policy.

## Eligibility and checks

- Accept all editions of 64-bit Windows 10 from build 10240 and Windows 11 on x64 and ARM64. Preserve earlier release evidence.
- The corrected installer replaces the launcher as well as the application. An in-app upgrade from 0.8.3 keeps its previous launcher. The updater accepts only higher versions, so an earlier 0.9.0 copy also needs the [corrected installer](../FIRST-START.md#install-or-update-090).
- Check the signed publisher list on startup, about every 15 minutes while running and on **Updates → Check online**. Checking reads metadata only. Installation probes must never poll a live feed. No wake service or scheduled task runs while the app is closed.
- The built-in HTTPS stable-v3 feed and bundled publisher public key determine whether a newer release is required. AI permissions, custom sources and manual trust settings remain separate. The check sends no audit records, prompts, credentials, profiles or local paths.

## Required action and offline behavior

1. Recheck the signature and installed platform before accepting a saved publisher notice. Reject invalid metadata. Without a verified newer release, an outage allows local work. A known requirement persists across disconnection and restart.
2. Allow active operations to finish. Block new audits and resumes once the required release is known. When idle, show **Update required** with the running version, target version and **Download and install**. One action starts the download and authorizes verification, installation and restart. There is no separate install confirmation.
3. Display the stage and percentage as the operation progresses. Show observed bytes if the server provides no total. Resume partial transfers only for the same signed release, architecture and hash. Verify the signed package, complete file list, file hashes, private runtime, processor type, launcher protocol and publisher key. Recheck the cached package and current requirement before staging.

## Restart and recovery

1. Wait for active work and file owners. Pause the learning controller during staging and resume it if staging fails. Preserve the previous program, back up application data and write the launcher journal only after verification. An isolated plugin audit defers activation. Idle MCP readers exit cooperatively when the journal appears.
2. Restart through the independent launcher. The corrected launcher continues progress reporting while the desktop is closed. Check the staged files, swap directories, verify startup and restore the previous program on failure. Recover an interrupted transaction at next launch.
3. Retain the attempted version beside the launcher. After rollback or interruption, require a deliberate retry before returning to that version. This prevents a repeated restart loop. If the restored program is 0.8.3, use the [installer recovery steps](../FIRST-START.md#if-the-app-returns-to-083).

## Verification

- `engine/tests/test_automatic_updates.py` exercises both payloads with ephemeral publisher keys, simulated HTTPS, tampering, retry and rollback, private audit leases, and a real subprocess holding an open client pipe.
- `engine/tests/test_update_download_recovery.py` and `engine/tests/test_updates_release.py` cover resumed downloads, file validation, staging and preservation.
- The installed WPF integration test checks locked update controls, suppression of live checks during probes and the restart guard for a completed audit that still owns files.
- `scripts/verify_windows_update.py` must run on each supported Windows target. It keeps an installed plugin open while preparing a signed synthetic stage and verifies launcher activation, rollback and recovery. Source or cross-build results alone cannot satisfy this gate.
