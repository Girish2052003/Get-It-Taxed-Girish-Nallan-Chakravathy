# Publishing and maintaining Get It Taxed

**Release procedure for 0.4.0 and later.** The following seven-payload build, installation and signing paths are implemented. A source-bound draft is staged only after native and universal installation gates pass. Signed-package and historical upgrade gates must pass before publication; the stable feed activates afterward. The attached receipts establish the outcome of each publication.

## Installation and data

Each payload includes its matching private Python, native engine dependencies, desktop runtime and independent startup/recovery components. Windows retains WPF; Linux and macOS package the Avalonia desktop using the same private-engine transport.

| Target | Installer / default program location | Separate private application data | Credential backend |
|---|---|---|---|
| `win-x86`, `win-x64`, `win-arm64` | Universal `GetItTaxed-0.4.0-Setup.exe` / `%LOCALAPPDATA%\Programs\Get It Taxed` | `%LOCALAPPDATA%\GetItTaxed` | Windows DPAPI |
| `linux-x64`, `linux-arm64` | `GetItTaxed-0.4.0-Linux-Universal.deb` / `~/.local/opt/get-it-taxed` | Absolute `$XDG_DATA_HOME/GetItTaxed`, otherwise `~/.local/share/GetItTaxed` | Persistent desktop Secret Service |
| `osx-x64`, `osx-arm64` | `GetItTaxed-0.4.0-macOS-Universal.pkg` / `~/Applications/Get It Taxed.app` | `~/Library/Application Support/GetItTaxed` | macOS Keychain |

The Windows universal alias is `GetItTaxed-Setup.exe`; per-architecture installers are also produced. The Linux Universal `.deb` declares `Architecture: all` because it carries both native seeds, not because one binary runs on every processor. Its `/usr/bin/get-it-taxed` launcher selects Linux x64/ARM64 from measured OS identity and uses the matching bundled bootstrap, with no system Python dependency. The installer-owned seeds reside below `/usr/lib/get-it-taxed`; first ordinary-user launch verifies and creates the writable per-user application. It must not be run as root. A repeat seed launch preserves an existing recognized same-platform user copy. `GetItTaxed-0.4.0-Linux-Universal.tar.gz` provides the equivalent native-selection path. The macOS Universal `.pkg` selects a native component and advertises only the current-user-home install domain. Its replaceable application lives under `Contents/Resources/runtime/app`.

All seven targets produce `GetItTaxed-0.4.0-{Windows|Linux|macOS}-{architecture}.zip` portables. Separate Linux `.deb`/`.tar.gz` and macOS `.pkg`/`.app.zip` outputs remain available for target-specific checks. Universal installers use exact tested portables and require their own native installed-selection receipts; an assembly manifest alone does not establish acceptance.

macOS packages require macOS 14+. Linux CI uses Ubuntu 24.04 on both native architectures; other distributions must satisfy the measured GLIBC requirement and declared desktop libraries. A bundled Python/.NET runtime does not replace the operating system's display, graphics, keyring or system libraries.

Native Windows ARM64 requires Windows 11 22H2 or newer and Windows .NET Framework 4.8.1 for the startup/recovery launcher. An enabled manual x64-on-ARM64 choice has its own installed audit gate; the desktop and Python must actually execute as x64 under emulation, and the managed startup component is measured separately. Automatic selection never silently falls back to it. The Windows x86 payload is tested as an actual 32-bit process under WOW64 on x64 Windows, not on a native 32-bit Windows operating system. Linux x86, ARM32, RISC-V, native ChromeOS and unknown OS/processor combinations are not implemented. See [Windows architectures](specs/windows-architectures.md) and [release evidence](RELEASE-VALIDATION.md#native-deployment-and-update-gates). Source declarations and cross-builds alone do not establish native acceptance.

The signed payload marker and actual binaries identify the installed platform. Signed updates and rollback must retain that platform. Changing architecture requires the tested installer path: it replaces only an identified application's program subtree, clears obsolete native extensions and architecture-specific recovery folders, and preserves the separate private data directory. It rejects unrelated populated destinations, filesystem links and pending update transactions.

Uninstalling program files does not deliberately delete audit history or client reports. Back up the data directory and reports. DPAPI, Keychain and Secret Service entries belong to the relevant user/OS store and are scoped to the application data directory. Do not promise portability of encrypted credential blobs across accounts or operating systems. Linux/macOS store availability and lock state are visible in Providers; explicit Unlock uses the OS-owned prompt. Missing/locked stores never trigger plaintext or implicit session-only storage. Unpackaged tests may explicitly select development-only memory credentials; release packages reject that override.

## Publisher update protocol

1. Make and test the code change in the repository.
2. Build and execute all seven payloads within their stated native or WOW64 scope. Windows uses `packaging/build.ps1 -Architecture x86|x64|arm64`; matching POSIX hosts use `python packaging/build-posix.py --platform linux-x64|linux-arm64|osx-x64|osx-arm64`. Build the universal Windows installer from the exact tested Windows portables with `packaging/build-universal.ps1`. The POSIX assembler uses `python packaging/build-universal-posix.py --os linux|osx --x64-portable PATH --arm64-portable PATH --output DIR`.
3. Validate real installed desktop/private-engine execution and the independent report oracle on each target, native credentials, actual local-runtime/model lifecycle, native identity and recovery. Universal installers require automatic native selection on both architectures of each OS; Windows also requires the explicitly enabled x64 compatibility/migration case on ARM64 and x86 compatibility/migration case on x64. A POSIX `--skip-desktop-tests` build is preparation only. Retain the resulting exact portables and installers in a source-bound draft release.
4. Sign each platform's package manifest using the private Ed25519 publisher key, kept outside this public repository.
5. Combine all seven authenticated platform feeds and the separately signed legacy Windows x64 envelope. Reconstruct and inspect the seven `.gitu` packages, then execute all eight actual historical-client upgrade/rollback/re-upgrade cases against those exact candidate bytes. Publish the draft only after all these gates pass; activate the stable feed afterward. The app can import its matching package while offline.
6. Anna chooses Download/Install or Import package. The app checks the pinned public key, installed platform, version compatibility and every file hash, then stages the new version.
7. Once the app closes, the independent startup component owns activation, swaps directories, runs startup checks, and restores the previous verified application if startup fails. Journalled interrupted moves recover on reopening. Configuration, credentials, history and memory remain in their separate stores. Rollback uses the retained previous application folder and the installed platform identity.

The first install establishes trust in the bundled public key. An authorized publisher-key rotation must be delivered through an already trusted update or explicitly configured by the user. Protect the private key; losing it requires a deliberate trust migration. Never put it in a repository or an unsigned update feed.

## Package contract

A `.gitu` file is a ZIP containing `manifest.json`, `signature.ed25519`, and every application file under `app/`. The signature is base64 Ed25519 over canonical UTF-8 JSON (sorted keys, compact separators, no ASCII escaping). The manifest contains version, one of the seven platform identifiers, minimum engine version, release notes, and a map of every relative file path to SHA-256. POSIX manifests additionally sign `executable_files`; extraction applies only the committed 0755/0644 modes. The hashed `app/engine/getittaxed/release-platform.txt` marker must agree with the manifest and actual PE/ELF/Mach-O application anchors. Extra files, duplicate paths, traversal/unsafe paths, symlinks/special files, privileged modes, invalid signatures, foreign platforms and mismatched hashes are rejected.

A platform feed has `release` and `signature` fields; its signed release contains `platform` as well as `version`, `download_url`, `sha256` and `release_notes`. The combined public feed retains the original top-level `release` and `signature` for older Windows x64 clients, and adds a `releases` map keyed by all seven platform identifiers, each containing its own signed envelope. The legacy signed object contains exactly its original four fields, without `platform`; it is signed separately, not edited after signing. The download SHA-256 covers the complete matching `.gitu` archive. No other platform can fall back to the legacy Windows x64 envelope. Selection uses the installed payload, so an x64-on-ARM64 installation remains an x64 update client.

Interrupted downloads retain bounded partial bytes and a commitment to the signed version/platform/hash. A matching server range response can resume them; changed or inconsistent content cannot bypass the complete final archive hash, signature, file-population or native-platform checks. Feed and download requests obey the saved network mode. `auto_check` and `auto_download` are separate preferences, disabled by default; the actual desktop performs enabled automatic work only while idle and online, at most every six hours. Download/inspection never authorizes activation. Install/restart and rollback remain separate user actions.

On Linux/macOS, the stable `GetItTaxed` launcher runs `bootstrap/launcher.py` with its independent private CPython runtime and pinned public key. It does not import the replaceable engine to recover a broken update. File locks survive into the desktop process; staged population/modes and signed commitments are rechecked before activation. The initial installed `manifest.json` must still match the exact current application before the first rollback baseline is created; changed or missing commitments fail rather than being replaced with hashes of whatever files happen to be present. Legacy Windows 0.1.0/0.2.0 baseline compatibility is kept explicitly in its separate path.

## Diagnostics

Use the application's opt-in diagnostics export. It intentionally excludes source contents, template text, paths, prompts, credentials and issue text. To reproduce a client-specific logic failure, create a synthetic equivalent or obtain explicit permission to share the necessary evidence separately.

## Operating-system publisher identity

Ed25519 update authenticity and a Windows-trusted Authenticode certificate serve different purposes. `packaging/sign-authenticode.ps1` signs the launcher, desktop executable and installer when `GETITTAXED_SIGNING_CERT_SHA1` identifies a code-signing certificate with its private key in the build user's certificate store. It uses SHA-256, RFC3161 timestamping and Windows trust verification. A configured signing failure blocks the build. No CA-issued certificate has been supplied for this deployment; an unsigned build must not be described as a Windows-verified publisher. Do not instruct users to disable security software.

Windows publisher certification and Apple Developer ID signing/notarization are explicitly excluded from the current round; no purchase is required to complete the agreed deployment work. They remain separate OS trust mechanisms. The implemented `.pkg`/`.app` packaging does not establish Gatekeeper-trusted publisher identity without an actual signing/notarization receipt. Linux package creation and a published SHA-256 likewise do not imply an independently trusted operating-system package repository. The pinned application-update signature remains its own trust mechanism on all seven targets.

## First publisher handoff

The separate `GetItTaxed-Publisher-Key-Backup.zip` is for Girish only. Keep it private and keep an offline backup. It contains the private key matching the public key bundled in this first release. It must not be sent with Anna's installer, committed, or uploaded as a public release asset.

The main-branch build workflow must pass the full engine suite, all seven platform packaging jobs and all required universal-installer cases before staging a draft. An existing draft is reused only when its target and build receipt identify the exact current source commit; a different source is rejected instead of silently signing stale bytes. A new application version uses a new release identity and authenticated package commitment. GitHub immutable-release protection is not enabled. Generated evidence on the target release must match its verified CI result; signing a different binary under an old commitment is never valid. Increment `engine/getittaxed/__init__.py` for a new release; both build paths take the version from that file and reject a conflicting explicit version. Native receipts identify the OS/processor, actual processes, installed reports, credential store and tested recovery cases. Do not relabel headless form tests or cross-compilation as native GUI execution.

After downloading and verifying all seven tested portables into separate folders, use the publisher-only signing tool for each platform. Preserve committed POSIX executable modes with `scripts/posix_portable.py` when extracting a POSIX archive. The Windows x64 update retains its legacy asset name; every other platform has an explicit OS/architecture suffix. For example, the two Windows commands are:

```powershell
python scripts/sign_release.py C:\Releases\GetItTaxed-x64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.4.0.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.4.0/GetItTaxed-0.4.0.gitu `
  --feed publisher\v0.4.0\x64\feed.json

python scripts/sign_release.py C:\Releases\GetItTaxed-arm64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.4.0-Windows-arm64.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.4.0/GetItTaxed-0.4.0-Windows-arm64.gitu `
  --feed publisher\v0.4.0\arm64\feed.json
```

Use the same signer for each verified Linux/macOS portable, with its exact asset name from the table below. The signer checks the build manifest, embedded public key, application population and bytes, native anchors and signed POSIX executable modes. Its ZIP_STORED package uses fixed timestamps and ordering so hosted CI can reproduce exactly the same bytes from public signed metadata. It prints only package metadata and hashes. The private key never enters the package, feed, GitHub repository or hosted build.

Extract only `manifest.json` and `signature.ed25519` from each signed `.gitu` into its matching metadata directory beside that platform's `feed.json`. Do not copy application binaries, the `.gitu` archive or the private key into publisher metadata. The committed layout is:

| Platform / public metadata directory | Exact signed update asset |
|---|---|
| `win-x64` / `publisher/v0.4.0/x64/` | `GetItTaxed-0.4.0.gitu` |
| `win-x86` / `publisher/v0.4.0/x86/` | `GetItTaxed-0.4.0-Windows-x86.gitu` |
| `win-arm64` / `publisher/v0.4.0/arm64/` | `GetItTaxed-0.4.0-Windows-arm64.gitu` |
| `linux-x64` / `publisher/v0.4.0/linux-x64/` | `GetItTaxed-0.4.0-Linux-x64.gitu` |
| `linux-arm64` / `publisher/v0.4.0/linux-arm64/` | `GetItTaxed-0.4.0-Linux-arm64.gitu` |
| `osx-x64` / `publisher/v0.4.0/osx-x64/` | `GetItTaxed-0.4.0-macOS-x64.gitu` |
| `osx-arm64` / `publisher/v0.4.0/osx-arm64/` | `GetItTaxed-0.4.0-macOS-arm64.gitu` |

Each platform directory contains only `manifest.json`, `signature.ed25519` and `feed.json`. `publisher/v0.4.0/feed.json` contains the seven exact signed platform envelopes and the separately signed legacy envelope. Set `publisher/current.json` to `{"version":"0.4.0"}` only when intentionally publishing that tested version; this is a separate publication step after the source-bound draft is ready.

Generate the combined feed with the private key, then verify the exact public metadata without it:

```powershell
python scripts/combine_update_feeds.py publisher\v0.4.0 `
  --public-key engine\getittaxed\release-public-key.txt `
  --key-file D:\Private\get-it-taxed-release-key.pem

python scripts/combine_update_feeds.py publisher\v0.4.0 `
  --public-key engine\getittaxed\release-public-key.txt --verify
```

`--verify` does not sign or write files. It authenticates all seven platform manifests and feeds, checks their shared version and exact asset identities, and verifies that the combined root feed contains those same envelopes and the correct legacy Windows x64 commitment. Missing, relabelled or mismatched platforms fail the publication gate.

The `publish-update.yml` workflow downloads all seven tested portables from the draft, verifies their build hashes and requires the candidate source tree to match the publisher checkout outside `publisher/` and `updates/`. It authenticates signed metadata, reconstructs each package and verifies its signed download hash. The actual published Windows x64 0.1.0/0.2.0 clients and all six published 0.3.0 native clients execute upgrade, rollback and re-upgrade against those exact bytes. Their records retain original credentials, task counters, source history and approved memory. Separate current-client inspection gates authenticate every candidate platform. Publication uploads the update packages and exact verification records only after those checks pass, publishes the draft and then activates `updates/stable.json`.

The 0.3.0 release supplies genuine previous native clients for Windows ARM64 and Linux/macOS. Windows x86 is newly introduced and has no historical x86 release; its current-package checks must not be labelled an upgrade from a previous x86 version. Rollback preserves the files of newer memory features, while an older binary is only required to understand record forms that existed in that version. Re-upgrade restores interpretation of the newer supported forms. Exact native evidence records these distinctions.

The public online-delivery workflow starts after successful publisher completion or an actual stable-feed change. A code-only merge does not test the older feed as though it were the new release. Manual revalidation may specify the expected activated version. The readiness check requires a target newer than both previous Windows clients and an activated feed identical to that target's publisher metadata; it does not replace authentication. Both original bundled x64 Windows clients must independently authenticate and download the real public HTTPS package. Their outer test launcher uses only the Python standard library. Additional jobs on all seven payload targets within their measured execution scope use the current bundled clients to select, download and inspect the correct public platform package. Their `native-online-*.json` evidence records same-version distribution verification, not a version upgrade.

An ordinary signed application update replaces the `app` directory. Startup/recovery components live outside it. A bootstrap/launcher protocol upgrade or architecture change requires a tested new installer. Native update checks exercise healthy activation, rollback, broken engine/desktop startup, changed staged files, interrupted directory moves, foreign-platform rejection and applicable executable-mode validation. POSIX also verifies that the desktop retains the installation lock if its original launcher process dies.

Version 0.4.0 defaults to `https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json`. Existing unset update sources migrate to that feed; an explicitly saved custom or blank source remains the user's choice. Network policy still applies and update checks do not silently enable internet access. Existing clients can obtain the authenticated matching update from the active public feed or import their matching signed offline package. Online update distribution is operational only after the publisher workflow has actually published the matching package and activated the signed feed.

## Memory and model-runtime data

Audit memory is stored under the private data directory in `memory/`, with a versioned SQLite database and content-addressed retained artifacts. Its application-level export/import format carries records and integrity-checked artifacts between supported installations, independently of OS, model provider or application binaries. Imported knowledge returns to pending approval rather than inheriting another installation's engine-verification label. Credentials, machine-specific runtime executables and model weights are separate and do not become portable through a memory export.

Managed local inference lives in the private data directory, outside replaceable program files. Official asset selection follows measured native OS/processor; unknown identity fails rather than silently choosing emulation. Archive snapshots, hashes, confined extraction, executable identity and loopback process ownership are checked. Actual hardware discovery and model-size ranking are advisory; measurements do not prove GPU acceleration or audit quality. See [hardware and managed runtimes](specs/hardware-and-managed-runtimes.md). Do not copy weights, client memory exports or evidence snapshots into the public repository. Backups can contain confidential historical workbooks and need the same handling as those originals.

An active model switch keeps the original execution limits, ledger identity and consumed budgets. Each sanitized configuration revision records its predecessor and content hash. The separate configuration-switch journal makes an interrupted credential/settings transaction visible and blocks ordinary resume until the desired configuration is explicitly reapplied. No credential values enter that revision history.

No filesystem immutability flag or restriction on changing Anna's templates, SOURCE, model preferences or supported settings is required. Retained hashes describe the inputs and packages that actually ran; changed business inputs are captured by a new audit.

### Windows x86 retained-history boundary

The x86 private engine supports new SQLite source storage. The legacy DuckDB
reader is unavailable in that 32-bit dependency stack. Before an installer
switches an existing default-data installation to x86, it checks for retained
legacy DuckDB indexes and refuses the change if they are present or the bounded
check is incomplete. Existing application and private-data bytes remain intact;
Anna can keep the recommended native x64 installation. Clean SQLite-only x86
migration has its own installed-data verification. Portable copies or custom CLI
data paths still need the same compatible historical reader; detecting a
processor cannot manufacture that dependency.
