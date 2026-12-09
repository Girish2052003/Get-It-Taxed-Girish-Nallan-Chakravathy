# Publishing and maintaining Get It Taxed

## Installation and data

The installer deploys per-user to `%LOCALAPPDATA%\Programs\Get It Taxed\app`. Its embedded Python is private to the application, and the .NET runtime is self-contained. User configuration, encrypted credentials, audit ledger and run snapshots live separately at `%LOCALAPPDATA%\GetItTaxed`.

Uninstalling program files does not deliberately delete audit history or client reports. Back up the data directory and reports. Windows DPAPI credentials are tied to the user's Windows identity and may need re-entry on a replacement computer; do not promise portability of encrypted credential blobs.

## Publisher update protocol

1. Make and test the code change in the repository.
2. Build the Windows package using the workflow or `packaging/build.ps1`.
3. Independently validate the installer and representative audit runs.
4. Sign the package manifest using the private Ed25519 publisher key, kept outside this public repository.
5. Publish the signed `.gitu` package and an optional signed feed. The app can import the package while offline.
6. Anna chooses Download/Install or Import package. The app checks the pinned public key, version compatibility and every file hash, then stages the new version.
7. Once the app closes, activation swaps directories, runs startup checks, and restores the previous version if startup fails. Configuration and history remain in their separate data directory. A rollback control restores the previous application folder.

The first install establishes trust in the bundled public key. An authorized publisher-key rotation must be delivered through an already trusted update or explicitly configured by the user. Protect the private key; losing it requires a deliberate trust migration. Never put it in a repository or an unsigned update feed.

## Package contract

A `.gitu` file is a ZIP containing `manifest.json`, `signature.ed25519`, and every application file under `app/`. The signature is base64 Ed25519 over canonical UTF-8 JSON (sorted keys, compact separators, no ASCII escaping). The manifest contains version, platform `win-x64`, minimum engine version, release notes, and a map of every relative file path to SHA-256. Extra files, duplicate paths, unsafe Windows paths, symlinks, invalid signatures and mismatched hashes are rejected.

A feed is JSON `{release:{version,download_url,sha256,release_notes},signature:<base64>}` signed with the same canonical rule. The download SHA-256 covers the complete `.gitu` archive. The selected feed and download must comply with network mode. No forced update or online activation occurs.

## Diagnostics

Use the application's opt-in diagnostics export. It intentionally excludes source contents, template text, paths, prompts, credentials and issue text. To reproduce a client-specific logic failure, create a synthetic equivalent or obtain explicit permission to share the necessary evidence separately.

## Windows publisher identity

Ed25519 update authenticity and a Windows-trusted Authenticode certificate serve different purposes. `packaging/sign-authenticode.ps1` signs the launcher, desktop executable and installer when `GETITTAXED_SIGNING_CERT_SHA1` identifies a code-signing certificate with its private key in the build user's certificate store. It uses SHA-256, RFC3161 timestamping and Windows trust verification. A configured signing failure blocks the build. No CA-issued certificate has been supplied for this deployment; an unsigned build must not be described as a Windows-verified publisher. Do not instruct users to disable security software.

## First publisher handoff

The separate `GetItTaxed-Publisher-Key-Backup.zip` is for Girish only. Keep it private and keep an offline backup. It contains the private key matching the public key bundled in this first release. It must not be sent with Anna's installer, committed, or uploaded as a public release asset.

The repository's main-branch release workflow waits for both engine tests and native Windows packaging checks, then publishes each version once. It does not replace already published binary assets. Increment `engine/getittaxed/__init__.py` for a new release; the Windows build takes its version from that file and rejects a conflicting explicit version.

After downloading and unpacking the tested portable release, use the publisher-only signing tool:

```powershell
python scripts/sign_release.py C:\Releases\GetItTaxed `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.3.0.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.3.0/GetItTaxed-0.3.0.gitu `
  --feed C:\Releases\stable.json
```

The signer checks the build manifest, embedded public key and every application byte before signing. Its ZIP_STORED package uses fixed timestamps and ordering so hosted CI can reproduce exactly the same bytes from public signed metadata. It prints only package metadata and hashes. The private key never enters the package, feed, GitHub repository or hosted build.

After signing, copy only `manifest.json`, `signature.ed25519` and the signed feed as `feed.json` into `publisher/v0.3.0/`. Set `publisher/current.json` to `{"version":"0.3.0"}`. The `publish-update.yml` workflow downloads the tested portable release, authenticates the metadata, reconstructs the package and verifies its signed download hash. A native Windows job then installs the actual update using the previously published 0.1.0 and 0.2.0 engines, checks the new desktop, retained DPAPI credential and task ledger, and tests rollback and re-upgrade from each version. Approved audit-memory bytes created after the upgrade must also survive rollback and re-upgrade. Only after these gates pass does it upload the update asset and activate `updates/stable.json`.

The public online-delivery workflow starts after successful publisher completion or an actual stable-feed change. A code-only merge does not test the older feed as though it were the new release. Manual revalidation may specify the expected activated version. The readiness check requires a target newer than both previous clients and an activated feed identical to that target's publisher metadata; it does not replace authentication. Both original bundled Windows clients must still independently authenticate and download the real public HTTPS package. The outer online test launcher uses only the Python standard library, so it cannot accidentally depend on the current engine's installed packages.

An ordinary signed application update replaces the `app` directory. The small startup/recovery launcher lives outside that directory. A launcher protocol upgrade requires a tested new installer, which is an intentional compatibility boundary. Windows-native update regression checks exercise healthy activation, rollback, broken engine startup, changed staged files and recovery after interrupted directory moves.

Version 0.3.0 defaults to `https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json`. Existing unset update sources migrate to that feed; an explicitly saved custom or blank source remains the user's choice. Network policy still applies and update checks do not silently enable internet access. On an existing 0.1.0 installation, import the signed 0.3.0 package or use the new installer. Online update distribution is operational only after the publisher workflow has actually published the matching package and activated the signed feed.

## Memory and model-runtime data

Audit memory is stored under the private data directory in `memory/`, with a versioned SQLite database and content-addressed retained artifacts. Managed local inference lives in a separate private data directory, not in replaceable application files. Do not copy model weights, client memory exports or evidence snapshots into the public repository. Backups can contain confidential historical workbooks and require the same handling as those originals. Imported knowledge returns to pending approval rather than inheriting another installation's engine-verification label.

An active model switch keeps the original execution limits, ledger identity and consumed budgets. Each sanitized configuration revision records its predecessor and content hash. The separate configuration-switch journal makes an interrupted credential/settings transaction visible and blocks ordinary resume until the desired configuration is explicitly reapplied. No credential values enter that revision history.
