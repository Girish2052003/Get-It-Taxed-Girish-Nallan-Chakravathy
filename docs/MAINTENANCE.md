# Publishing and maintaining Get It Taxed

## Installation and data

The universal installer, `GetItTaxed-0.3.0-Setup.exe` (also distributed as `GetItTaxed-Setup.exe`), deploys per-user to `%LOCALAPPDATA%\Programs\Get It Taxed\app`. Automatic selection uses the native Windows architecture: x64 or ARM64. Each payload includes its matching private Python, native dependencies, launcher and self-contained .NET desktop runtime. User configuration, encrypted credentials, audit ledger and run snapshots live separately at `%LOCALAPPDATA%\GetItTaxed`.

Native ARM64 requires Windows 11 22H2 or newer and Windows .NET Framework 4.8.1 for the startup/recovery launcher. An enabled manual x64-on-ARM64 choice is compatibility execution through Windows emulation and has its own installed audit gate; automatic selection never silently falls back to it. x86, ARM32, RISC-V and unrecognized Windows architectures are unsupported. See [Windows architectures](specs/windows-architectures.md) for the selection, packaging and evidence contract. The architecture matrix remains a release gate; source declarations and cross-builds alone do not establish native acceptance.

The immutable payload marker and actual binaries identify the installed platform. Signed updates and rollback must retain that platform. Changing architecture requires the tested installer path: it replaces only an identified application's program subtree, clears obsolete native extensions and architecture-specific recovery folders, and preserves the separate private data directory. It rejects unrelated populated destinations, filesystem links and pending update transactions.

Uninstalling program files does not deliberately delete audit history or client reports. Back up the data directory and reports. Windows DPAPI credentials are tied to the user's Windows identity and may need re-entry on a replacement computer; do not promise portability of encrypted credential blobs.

## Publisher update protocol

1. Make and test the code change in the repository.
2. Build and execute both native Windows packages using the workflow, or `packaging/build.ps1 -Architecture x64|arm64` on each matching native Windows host. Build the universal installer from those exact tested portables with `packaging/build-universal.ps1`.
3. Independently validate automatic native installation on both architectures and the explicitly enabled x64 compatibility installation on ARM64, including actual WPF audit execution and the independent report oracle.
4. Sign each platform's package manifest using the private Ed25519 publisher key, kept outside this public repository.
5. Combine the two authenticated platform feeds and the separately signed legacy x64 envelope. Publish both `.gitu` packages only after the package-inspection and actual previous-version upgrade gates pass. The app can import its matching package while offline.
6. Anna chooses Download/Install or Import package. The app checks the pinned public key, installed platform, version compatibility and every file hash, then stages the new version.
7. Once the app closes, activation swaps directories, runs startup checks, and restores the previous version if startup fails. Configuration and history remain in their separate data directory. A rollback control restores the previous application folder.

The first install establishes trust in the bundled public key. An authorized publisher-key rotation must be delivered through an already trusted update or explicitly configured by the user. Protect the private key; losing it requires a deliberate trust migration. Never put it in a repository or an unsigned update feed.

## Package contract

A `.gitu` file is a ZIP containing `manifest.json`, `signature.ed25519`, and every application file under `app/`. The signature is base64 Ed25519 over canonical UTF-8 JSON (sorted keys, compact separators, no ASCII escaping). The manifest contains version, platform `win-x64` or `win-arm64`, minimum engine version, release notes, and a map of every relative file path to SHA-256. The hashed `app/engine/getittaxed/release-platform.txt` marker must agree with the manifest and actual binaries. Extra files, duplicate paths, unsafe Windows paths, symlinks, invalid signatures, foreign platforms and mismatched hashes are rejected.

A platform feed has `release` and `signature` fields; its signed release contains `platform` as well as `version`, `download_url`, `sha256` and `release_notes`. The combined public feed retains the original top-level `release` and `signature` for older x64 clients, and adds a `releases` map keyed by `win-x64` and `win-arm64`, each containing its own signed platform envelope. The legacy signed object contains exactly its original four fields, without `platform`; it is signed separately, not edited after signing. The download SHA-256 covers the complete matching `.gitu` archive. ARM64 clients cannot fall back to the legacy x64 envelope. The selected feed and download must comply with network mode. No forced update or online activation occurs.

## Diagnostics

Use the application's opt-in diagnostics export. It intentionally excludes source contents, template text, paths, prompts, credentials and issue text. To reproduce a client-specific logic failure, create a synthetic equivalent or obtain explicit permission to share the necessary evidence separately.

## Windows publisher identity

Ed25519 update authenticity and a Windows-trusted Authenticode certificate serve different purposes. `packaging/sign-authenticode.ps1` signs the launcher, desktop executable and installer when `GETITTAXED_SIGNING_CERT_SHA1` identifies a code-signing certificate with its private key in the build user's certificate store. It uses SHA-256, RFC3161 timestamping and Windows trust verification. A configured signing failure blocks the build. No CA-issued certificate has been supplied for this deployment; an unsigned build must not be described as a Windows-verified publisher. Do not instruct users to disable security software.

## First publisher handoff

The separate `GetItTaxed-Publisher-Key-Backup.zip` is for Girish only. Keep it private and keep an offline backup. It contains the private key matching the public key bundled in this first release. It must not be sent with Anna's installer, committed, or uploaded as a public release asset.

The repository's main-branch release workflow waits for the full engine suite, both native Windows packaging jobs and all required universal-installer execution cases, then publishes each version once. It does not replace already published binary assets. Increment `engine/getittaxed/__init__.py` for a new release; the Windows build takes its version from that file and rejects a conflicting explicit version.

After downloading and unpacking both tested portable releases into separate folders, use the publisher-only signing tool for each architecture. The x64 update retains its legacy asset name; the ARM64 update has an explicit architecture suffix:

```powershell
python scripts/sign_release.py C:\Releases\GetItTaxed-x64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.3.0.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.3.0/GetItTaxed-0.3.0.gitu `
  --feed publisher\v0.3.0\x64\feed.json

python scripts/sign_release.py C:\Releases\GetItTaxed-arm64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.3.0-Windows-arm64.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.3.0/GetItTaxed-0.3.0-Windows-arm64.gitu `
  --feed publisher\v0.3.0\arm64\feed.json
```

The signer checks the build manifest, embedded public key and every application byte before signing. Its ZIP_STORED package uses fixed timestamps and ordering so hosted CI can reproduce exactly the same bytes from public signed metadata. It prints only package metadata and hashes. The private key never enters the package, feed, GitHub repository or hosted build.

Extract only `manifest.json` and `signature.ed25519` from each signed `.gitu` into its matching metadata directory beside that platform's `feed.json`. Do not copy application binaries, the `.gitu` archive or the private key into publisher metadata. The committed layout is:

| Location | Public contents |
| --- | --- |
| `publisher/v0.3.0/x64/` | x64 `manifest.json`, `signature.ed25519`, `feed.json` |
| `publisher/v0.3.0/arm64/` | ARM64 `manifest.json`, `signature.ed25519`, `feed.json` |
| `publisher/v0.3.0/feed.json` | Combined legacy x64 envelope and both signed platform envelopes |
| `publisher/current.json` | `{"version":"0.3.0"}` |

Generate the combined feed with the private key, then verify the exact public metadata without it:

```powershell
python scripts/combine_update_feeds.py publisher\v0.3.0 `
  --public-key engine\getittaxed\release-public-key.txt `
  --key-file D:\Private\get-it-taxed-release-key.pem

python scripts/combine_update_feeds.py publisher\v0.3.0 `
  --public-key engine\getittaxed\release-public-key.txt --verify
```

`--verify` does not sign or write files. It authenticates both platform manifests and feeds, checks their shared version and exact asset identities, and verifies that the combined root feed contains those same envelopes and the correct legacy x64 commitment. Set `publisher/current.json` only for the intended tested release.

The `publish-update.yml` workflow downloads both tested portables, authenticates this metadata, reconstructs each package and verifies its signed download hash. A native x64 Windows job installs the actual update using the previously published 0.1.0 and 0.2.0 engines, checks the new desktop, retained DPAPI credential and task ledger, and tests rollback and re-upgrade from each version. Approved audit-memory bytes created after the upgrade must also survive rollback and re-upgrade. Separate native x64 and ARM64 jobs use the actual current bundled client to inspect their exact signed packages. Only after these gates pass does publication upload `GetItTaxed-0.3.0.gitu` and `GetItTaxed-0.3.0-Windows-arm64.gitu`, attach evidence, and activate `updates/stable.json`.

This is the first native ARM64 release, so there is no previous published ARM64 application to use for a historical upgrade claim. Current-client same-version package inspection proves authentication and platform matching; it is not an upgrade test. Native recovery fixtures and actual previous x64 release upgrades remain separately identified in their receipts.

The public online-delivery workflow starts after successful publisher completion or an actual stable-feed change. A code-only merge does not test the older feed as though it were the new release. Manual revalidation may specify the expected activated version. The readiness check requires a target newer than both previous clients and an activated feed identical to that target's publisher metadata; it does not replace authentication. Both original bundled x64 Windows clients must still independently authenticate and download the real public HTTPS package. The outer online test launcher uses only the Python standard library, so it cannot accidentally depend on the current engine's installed packages. Additional native x64 and ARM64 jobs use the current bundled clients to select, download and inspect the correct public platform package. Their `native-online-*.json` evidence explicitly records same-version distribution verification, not a version upgrade.

An ordinary signed application update replaces the `app` directory. The small startup/recovery launcher lives outside that directory. A launcher protocol upgrade or architecture change requires a tested new installer, which is an intentional compatibility boundary. Windows-native update regression checks exercise healthy activation, rollback, broken engine startup, changed staged files, recovery after interrupted directory moves and engine/launcher rejection of a foreign-platform payload.

Version 0.3.0 defaults to `https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json`. Existing unset update sources migrate to that feed; an explicitly saved custom or blank source remains the user's choice. Network policy still applies and update checks do not silently enable internet access. On an existing 0.1.0 installation, import the signed 0.3.0 package or use the new installer. Online update distribution is operational only after the publisher workflow has actually published the matching package and activated the signed feed.

## Memory and model-runtime data

Audit memory is stored under the private data directory in `memory/`, with a versioned SQLite database and content-addressed retained artifacts. Managed local inference lives in a separate private data directory, not in replaceable application files. Do not copy model weights, client memory exports or evidence snapshots into the public repository. Backups can contain confidential historical workbooks and require the same handling as those originals. Imported knowledge returns to pending approval rather than inheriting another installation's engine-verification label.

An active model switch keeps the original execution limits, ledger identity and consumed budgets. Each sanitized configuration revision records its predecessor and content hash. The separate configuration-switch journal makes an interrupted credential/settings transaction visible and blocks ordinary resume until the desired configuration is explicitly reapplied. No credential values enter that revision history.
