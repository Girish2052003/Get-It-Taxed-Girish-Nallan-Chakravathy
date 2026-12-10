# Publishing and maintaining Get It Taxed

**Current release procedure for 0.5.0 and later.** The owner's 9 December 2026 instruction makes the five Windows/Linux payloads below the current publication scope. Historical Apple packages and their verification remain retained; optional Apple diagnostics do not authorize or block this publication. A source-bound draft is staged only after the required native, WOW64 and universal installation gates pass. Signed-package and historical upgrade gates must pass before publication; the stable feed activates afterward. These are required gates, and attached exact-source receipts establish their actual outcomes.

The unpublished 0.4.0 draft remains historical candidate evidence. Version 0.4.1 is the published Windows/Linux baseline. The 0.5.0 publisher must use its own exact tested portables and signatures; its gates do not reuse a previous build receipt.

## Optional learning packs and longitudinal evidence

The final build also runs the chronological learning-on/off comparison and
attaches `lifelong-learning.json` to the exact source-bound draft. Its synthetic
scope and unmeasured human/model-cost fields remain explicit. It supplements the
full financial, native, update and public-delivery gates.

Each of the five native process targets runs
`scripts/build_optional_ml_catalogue.py`. The editable
`scripts/optional_ml_policy.json` maps registry module requirements to tested
distribution versions. Default CPU groups are resolved as binary wheels only,
packed outside the application, admitted through the production validator and
executed in a clean private worker. A missing compatible binary is recorded as
unavailable; other build or execution failures fail the gate. There is no source
compilation or automatic pretrained-model download.

The release merger checks exact source identity, platform/Python metadata,
successful native verification and the bytes of every adjacent `.gitml` archive.
It requires receipts from all five current platforms. `ML-Catalogue.json` and the
actual packs are attached to the same draft and become public with that release.
The app's explicit **Find published ML packs** action reads that version's
catalogue; installation remains a separate authorized operation. Custom catalogue
and offline pack paths remain available. Never publish placeholder download URLs
or describe an absent native dependency as installed.

## Installation and data

Each payload includes its matching private Python, native engine dependencies, desktop runtime and independent startup/recovery components. Windows retains WPF; Linux packages the Avalonia desktop using the same private-engine transport.

| Target | Installer / default program location | Separate private application data | Credential backend |
|---|---|---|---|
| `win-x86`, `win-x64`, `win-arm64` | Universal `GetItTaxed-0.5.0-Setup.exe` / `%LOCALAPPDATA%\Programs\Get It Taxed` | `%LOCALAPPDATA%\GetItTaxed` | Windows DPAPI |
| `linux-x64`, `linux-arm64` | `GetItTaxed-0.5.0-Linux-Universal.deb` / `~/.local/opt/get-it-taxed` | Absolute `$XDG_DATA_HOME/GetItTaxed`, otherwise `~/.local/share/GetItTaxed` | Persistent desktop Secret Service |

The Windows universal alias is `GetItTaxed-Setup.exe`; per-architecture installers are also produced. The Linux Universal `.deb` declares `Architecture: all` because it carries both native seeds, not because one binary runs on every processor. Its `/usr/bin/get-it-taxed` launcher selects Linux x64/ARM64 from the kernel, actual ELF userland, libc family and measured GLIBC requirements, then uses the matching bundled bootstrap with no system Python dependency. The installer-owned seeds reside below `/usr/lib/get-it-taxed`; first ordinary-user launch verifies and creates the writable per-user application. It must not be run as root. A repeat seed launch preserves an existing recognized same-platform user copy. `GetItTaxed-0.5.0-Linux-Universal.tar.gz` provides the equivalent native-selection path.

The five current targets produce `GetItTaxed-0.5.0-{Windows|Linux}-{architecture}.zip` portables. Separate Linux `.deb`/`.tar.gz` outputs remain available for target-specific checks. Universal installers use exact tested portables and require their own installed-selection receipts; an assembly manifest alone does not establish acceptance.

The historical `osx-x64` and `osx-arm64` packages remain described by their 0.3.0 release evidence. `GetItTaxed-0.3.0-macOS-Universal.pkg` requires macOS 14+, selects a native component and installs in the current user's home at `~/Applications/Get It Taxed.app`; its replaceable application lives under `Contents/Resources/runtime/app`. Private data remains at `~/Library/Application Support/GetItTaxed`, with macOS Keychain credentials. Retained Apple packaging code and optional `.pkg`/`.app.zip` diagnostics do not promise a new 0.5.0 Apple asset.

Linux CI uses Ubuntu 24.04 on both native architectures; other distributions must satisfy the measured GLIBC requirement and declared desktop libraries. A bundled Python/.NET runtime does not replace the operating system's display, graphics, keyring or system libraries.

Native Windows ARM64 requires Windows 11 22H2 or newer and Windows .NET Framework 4.8.1 for the startup/recovery launcher. An enabled manual x64-on-ARM64 choice has its own installed audit gate; the desktop and Python must actually execute as x64 under emulation, and the managed startup component is measured separately. Automatic selection never silently falls back to it. The Windows x86 execution gate runs the actual 32-bit process under WOW64 on x64 Windows; there is no native 32-bit Windows OS runner in the current matrix. Linux x86, RISC-V, native ChromeOS and arbitrary other OS/processor combinations have no established application deployment acceptance. See [Windows architectures](specs/windows-architectures.md) and [release evidence](RELEASE-VALIDATION.md#native-deployment-and-update-gates). Source declarations and cross-builds alone do not establish native acceptance.

Linux `linux-arm32` is a preparation-only build identity mapped to the .NET `linux-arm` runtime. Its [cross-publish receipt](validation/arm32-crosspublish-0.4.0.json) records inspected hard-float binaries and a GLIBC 2.35 minimum. Native desktop, installer, credentials, inference and update acceptance still require their own execution evidence. ARM32 is excluded from current publisher feeds and the five-target release gate.

The signed payload marker and actual binaries identify the installed platform. Signed updates and rollback must retain that platform. Changing architecture requires the tested installer path: it replaces only an identified application's program subtree, clears obsolete native extensions and architecture-specific recovery folders, and preserves the separate private data directory. It rejects unrelated populated destinations, filesystem links and pending update transactions.

Uninstalling program files does not deliberately delete audit history or client reports. Back up the data directory and reports. DPAPI, Keychain and Secret Service entries belong to the relevant user/OS store and are scoped to the application data directory. Do not promise portability of encrypted credential blobs across accounts or operating systems. Linux/macOS store availability and lock state are visible in Providers; explicit Unlock uses the OS-owned prompt. Missing/locked stores never trigger plaintext or implicit session-only storage. Unpackaged tests may explicitly select development-only memory credentials; release packages reject that override.

## Publisher update protocol

1. Make and test the code change in the repository.
2. Build and execute all five current Windows/Linux payloads within their stated native or WOW64 scope. Windows uses `packaging/build.ps1 -Architecture x86|x64|arm64`; matching Linux hosts use `python packaging/build-posix.py --platform linux-x64|linux-arm64`. Build the universal Windows installer from the exact tested Windows portables with `packaging/build-universal.ps1`. The Linux assembler uses `python packaging/build-universal-posix.py --os linux --x64-portable PATH --arm64-portable PATH --output DIR`.
3. Validate real installed desktop/private-engine execution and the independent report oracle on each target, secure credentials, actual local-runtime/model lifecycle within its declared execution scope, native identity and recovery. Require all eight universal installer cases: Windows automatic x64 and ARM64, explicit x64-on-ARM64 and x86-on-x64 compatibility/migration, and Linux `.deb` plus `.tar.gz` on both x64 and ARM64. A POSIX `--skip-desktop-tests` build is preparation only. Retain the resulting exact portables and installers in a source-bound draft release.
4. Sign each platform's package manifest using the private Ed25519 publisher key, kept outside this public repository.
5. Combine all five authenticated Windows/Linux platform feeds and the separately signed legacy Windows x64 envelope. Reconstruct and inspect the five `.gitu` packages, then execute all eleven actual historical-client upgrade/rollback/re-upgrade cases against those exact candidate bytes: Windows x64 0.1.0 and 0.2.0, Windows x64/ARM64 and Linux x64/ARM64 from 0.3.0, and all five Windows/Linux clients from 0.4.1. Retain the explicit WOW64 execution mode for Windows x86. Preserve credentials, approved audit memory, original task attempt counts and new evaluated learning state in every applicable case. Publish the draft only after all these gates pass; activate the stable feed afterward. The app can import its matching package while offline.
6. Anna chooses Download/Install or Import package. The app checks the pinned public key, installed platform, version compatibility and every file hash, then stages the new version.
7. Once the app closes, the independent startup component owns activation, swaps directories, runs startup checks, and restores the previous verified application if startup fails. Journalled interrupted moves recover on reopening. Configuration, credentials, history and memory remain in their separate stores. Rollback uses the retained previous application folder and the installed platform identity.

The first install establishes trust in the bundled public key. An authorized publisher-key rotation must be delivered through an already trusted update or explicitly configured by the user. Protect the private key; losing it requires a deliberate trust migration. Never put it in a repository or an unsigned update feed.

## Package contract

A `.gitu` file is a ZIP containing `manifest.json`, `signature.ed25519`, and every application file under `app/`. The signature is base64 Ed25519 over canonical UTF-8 JSON (sorted keys, compact separators, no ASCII escaping). The manifest contains version, its exact installed platform identity, minimum engine version, release notes, and a map of every relative file path to SHA-256. Current publication uses the five Windows/Linux identities above; historical Apple packages retain their original identities and verification. POSIX manifests additionally sign `executable_files`; extraction applies only the committed 0755/0644 modes. The hashed `app/engine/getittaxed/release-platform.txt` marker must agree with the manifest and actual PE/ELF/Mach-O application anchors. Extra files, duplicate paths, traversal/unsafe paths, symlinks/special files, privileged modes, invalid signatures, foreign platforms and mismatched hashes are rejected.

A platform feed has `release` and `signature` fields; its signed release contains `platform` as well as `version`, `download_url`, `sha256` and `release_notes`. The required 0.5.0 combined public feed retains the original top-level `release` and `signature` for older Windows x64 clients, and adds a `releases` map keyed by exactly the five Windows/Linux platform identifiers, each containing its own signed envelope. Historical 0.3.0 metadata must still verify against its exact original six-platform map, including Apple. The version determines the expected population; omitted metadata cannot weaken verification. The legacy signed object contains exactly its original four fields, without `platform`; it is signed separately, not edited after signing. The download SHA-256 covers the complete matching `.gitu` archive. No other platform can fall back to the legacy Windows x64 envelope. Selection uses the installed payload, so an x64-on-ARM64 installation remains an x64 update client.

Interrupted downloads retain bounded partial bytes and a commitment to the signed version/platform/hash. A matching server range response can resume them; changed or inconsistent content cannot bypass the complete final archive hash, signature, file-population or native-platform checks. Feed and download requests obey the saved network mode. `auto_check` and `auto_download` are separate preferences, disabled by default; the actual desktop performs enabled automatic work only while idle and online, at most every six hours. Download/inspection never authorizes activation. Install/restart and rollback remain separate user actions.

On Linux/macOS, the stable `GetItTaxed` launcher runs `bootstrap/launcher.py` with its independent private CPython runtime and pinned public key. It does not import the replaceable engine to recover a broken update. File locks survive into the desktop process; staged population/modes and signed commitments are rechecked before activation. The initial installed `manifest.json` must still match the exact current application before the first rollback baseline is created; changed or missing commitments fail rather than being replaced with hashes of whatever files happen to be present. Legacy Windows 0.1.0/0.2.0 baseline compatibility is kept explicitly in its separate path.

## Diagnostics

Use the application's opt-in diagnostics export. It intentionally excludes source contents, template text, paths, prompts, credentials and issue text. To reproduce a client-specific logic failure, create a synthetic equivalent or obtain explicit permission to share the necessary evidence separately.

## Operating-system publisher identity

Ed25519 update authenticity and a Windows-trusted Authenticode certificate serve different purposes. `packaging/sign-authenticode.ps1` signs the launcher, desktop executable and installer when `GETITTAXED_SIGNING_CERT_SHA1` identifies a code-signing certificate with its private key in the build user's certificate store. It uses SHA-256, RFC3161 timestamping and Windows trust verification. A configured signing failure blocks the build. No CA-issued certificate has been supplied for this deployment; an unsigned build must not be described as a Windows-verified publisher. Do not instruct users to disable security software.

Windows publisher certification and Apple Developer ID signing/notarization are explicitly excluded from the current round; no purchase is required to complete the agreed deployment work. They remain separate OS trust mechanisms. The retained `.pkg`/`.app` packaging does not establish Gatekeeper-trusted publisher identity without an actual signing/notarization receipt. Linux package creation and a published SHA-256 likewise do not imply an independently trusted operating-system package repository. The pinned application-update signature remains its own trust mechanism for current and historical platform packages.

## First publisher handoff

The separate `GetItTaxed-Publisher-Key-Backup.zip` is for Girish only. Keep it private and keep an offline backup. It contains the private key matching the public key bundled in this first release. It must not be sent with Anna's installer, committed, or uploaded as a public release asset.

The main-branch build workflow must pass the full engine suite, all five Windows/Linux packaging jobs and all eight required universal-installer cases before staging a draft. Optional Apple diagnostic jobs cannot satisfy or block this current gate. An existing draft is reused only when its target and build receipt identify the exact current source commit; a different source is rejected instead of silently signing stale bytes. A new application version uses a new release identity and authenticated package commitment. GitHub immutable-release protection is not enabled. Generated evidence on the target release must match its verified CI result; signing a different binary under an old commitment is never valid. Increment `engine/getittaxed/__init__.py` for a new release; both build paths take the version from that file and reject a conflicting explicit version. Receipts identify the OS/processor, actual native or WOW64 processes, installed reports, credential store and tested recovery cases. Do not relabel headless form tests or cross-compilation as native GUI execution.

After downloading and verifying all five tested Windows/Linux portables into separate folders, use the publisher-only signing tool for each current platform. Preserve committed POSIX executable modes with `scripts/posix_portable.py` when extracting a POSIX archive. The Windows x64 update retains its legacy asset name; every other platform has an explicit OS/architecture suffix. For example, two Windows signing commands are:

```powershell
python scripts/sign_release.py C:\Releases\GetItTaxed-x64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.5.0.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.5.0/GetItTaxed-0.5.0.gitu `
  --feed publisher\v0.5.0\x64\feed.json

python scripts/sign_release.py C:\Releases\GetItTaxed-arm64 `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.5.0-Windows-arm64.gitu `
  --download-url https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.5.0/GetItTaxed-0.5.0-Windows-arm64.gitu `
  --feed publisher\v0.5.0\arm64\feed.json
```

Use the same signer for the verified Windows x86 and Linux portables, with their exact asset names from the table below. The signer checks the build manifest, embedded public key, application population and bytes, native anchors and signed POSIX executable modes. Its ZIP_STORED package uses fixed timestamps and ordering so hosted CI can reproduce exactly the same bytes from public signed metadata. It prints only package metadata and hashes. The private key never enters the package, feed, GitHub repository or hosted build.

Extract only `manifest.json` and `signature.ed25519` from each signed `.gitu` into its matching metadata directory beside that platform's `feed.json`. Do not copy application binaries, the `.gitu` archive or the private key into publisher metadata. The committed layout is:

| Platform / public metadata directory | Exact signed update asset |
|---|---|
| `win-x64` / `publisher/v0.5.0/x64/` | `GetItTaxed-0.5.0.gitu` |
| `win-x86` / `publisher/v0.5.0/x86/` | `GetItTaxed-0.5.0-Windows-x86.gitu` |
| `win-arm64` / `publisher/v0.5.0/arm64/` | `GetItTaxed-0.5.0-Windows-arm64.gitu` |
| `linux-x64` / `publisher/v0.5.0/linux-x64/` | `GetItTaxed-0.5.0-Linux-x64.gitu` |
| `linux-arm64` / `publisher/v0.5.0/linux-arm64/` | `GetItTaxed-0.5.0-Linux-arm64.gitu` |

Each platform directory contains only `manifest.json`, `signature.ed25519` and `feed.json`. `publisher/v0.5.0/feed.json` contains the five exact signed Windows/Linux platform envelopes and the separately signed legacy envelope. Existing `publisher/v0.3.0/` Apple metadata remains historical evidence and is not copied into the current release population. Set `publisher/current.json` to `{"version":"0.5.0"}` only when intentionally publishing that tested version; this is a separate publication step after the source-bound draft is ready.

Generate the combined feed with the private key, then verify the exact public metadata without it:

```powershell
python scripts/combine_update_feeds.py publisher\v0.5.0 `
  --public-key engine\getittaxed\release-public-key.txt `
  --key-file D:\Private\get-it-taxed-release-key.pem

python scripts/combine_update_feeds.py publisher\v0.5.0 `
  --public-key engine\getittaxed\release-public-key.txt --verify
```

`--verify` does not sign or write files. For current 0.5.0 metadata it authenticates all five Windows/Linux platform manifests and feeds, checks their shared version and exact asset identities, and verifies that the combined root feed contains those same envelopes and the correct legacy Windows x64 commitment. Historical 0.3.0 verification retains its original six-platform requirement. Missing, extra, relabelled or mismatched platforms fail the applicable publication gate.

The `publish-update.yml` workflow downloads all five tested Windows/Linux portables from the draft, verifies their build hashes and requires the candidate source tree to match the publisher checkout outside `publisher/` and `updates/`. It authenticates signed metadata, reconstructs each package and verifies its signed download hash. The eleven required historical cases are the actual published Windows x64 0.1.0/0.2.0 clients, Windows x64/ARM64 plus Linux x64/ARM64 clients from 0.3.0, and all five Windows/Linux clients from 0.4.1. The matrix and evidence collector derive their counts from `packaging/published-clients.json`. Publication refuses to proceed if the active stable version lacks its complete pinned historical portable population. The 0.4.1 pins retain the public GitHub release ID, asset IDs, exact SHA-256 digests and download URLs; this observed publication metadata does not invent a build-provenance or OS-signing result. Each executes upgrade, rollback and re-upgrade against those exact bytes. Their records retain original credentials, task counters, source history and approved memory. Separate current-client inspection gates authenticate every candidate platform. Publication uploads the update packages and exact verification records only after those checks pass, publishes the draft and then activates `updates/stable.json`.

The 0.3.0 release supplies genuine previous native clients for Windows and Linux; its Apple clients and their original signed metadata remain retained separately. Windows x86 was published with 0.4.1. Its 0.4.1 to 0.5.0 historical upgrade case runs the actual 32-bit private engine under explicitly declared WOW64 on Windows x64; its receipt must not claim native 32-bit Windows. This adds to the six older cases without removing any of them. Rollback preserves the files of newer memory features, while an older binary is only required to understand record forms that existed in that version. Re-upgrade restores interpretation of the newer supported forms. Exact execution evidence records these distinctions.

The public online-delivery workflow starts after successful publisher completion or an actual stable-feed change. A code-only merge does not test the older feed as though it were the new release. Manual revalidation may specify the expected activated version. The readiness check requires a target newer than both previous Windows clients and an activated feed identical to that target's publisher metadata; it does not replace authentication. Both original bundled x64 Windows clients must independently authenticate and download the real public HTTPS package. Their outer test launcher uses only the Python standard library. Additional jobs on all five current Windows/Linux targets within their measured native or WOW64 execution scope use the current bundled clients to select, download and inspect the correct public platform package. Their `native-online-*.json` evidence records same-version distribution verification, not a version upgrade.

An ordinary signed application update replaces the `app` directory. Startup/recovery components live outside it. A bootstrap/launcher protocol upgrade or architecture change requires a tested new installer. Native update checks exercise healthy activation, rollback, broken engine/desktop startup, changed staged files, interrupted directory moves, foreign-platform rejection and applicable executable-mode validation. POSIX also verifies that the desktop retains the installation lock if its original launcher process dies.

Versions since 0.4.1 default to `https://raw.githubusercontent.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/main/updates/stable.json`. Existing unset update sources migrate to that feed; an explicitly saved custom or blank source remains the user's choice. Network policy still applies and update checks do not silently enable internet access. A client can obtain an update only when the feed contains its authenticated matching platform package, or import a matching signed offline package. Historical Apple clients cannot select a Windows/Linux update. Online update distribution is operational only after the publisher workflow has actually published the matching package and activated the signed feed.

## Memory and model-runtime data

Audit memory is stored under the private data directory in `memory/`, with a versioned SQLite database and content-addressed retained artifacts. Its application-level export/import format carries records and integrity-checked artifacts between supported installations, independently of OS, model provider or application binaries. Imported knowledge returns to pending approval rather than inheriting another installation's engine-verification label. Credentials, machine-specific runtime executables and model weights are separate and do not become portable through a memory export.

AICL statistical learning is stored separately under `intelligence/`, including scoped feedback, JSON model state, held-out evaluation and model lifecycle records. The historical upgrade fixture fits one real preference model only after upgrading to the new application, freezes those exact files, checks that rollback and re-upgrade preserve them, and requires the new application to reuse the same evaluated model for identical predictions. The old binary is never required to understand the new learning store.

The first 0.5.0 memory initialization adds only `memory_entry_owners`, `memory_intelligence_revocations` and their declared indexes. Migration acceptance checks every legacy schema object, column and row, including unknown row shapes, and all retained artifact bytes before accepting this additive change. The new tables must start empty. The resulting database is then frozen for byte-for-byte rollback/re-upgrade checks.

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
