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

Ed25519 update authenticity and a Windows-trusted Authenticode certificate serve different purposes. The current build pipeline does not have a CA-issued code-signing certificate. Add protected certificate-based signing in the publisher's secure build environment before claiming a Windows-verified publisher. Do not instruct users to disable security software.

## First publisher handoff

The separate `GetItTaxed-Publisher-Key-Backup.zip` is for Girish only. Keep it private and keep an offline backup. It contains the private key matching the public key bundled in this first release. It must not be sent with Anna's installer, committed, or uploaded as a public release asset.

The repository's main-branch release workflow waits for both engine tests and native Windows packaging checks, then publishes each version once. It does not replace already published binary assets. Increment `engine/getittaxed/__init__.py` for a new release; the Windows build takes its version from that file and rejects a conflicting explicit version.

After downloading and unpacking the tested portable release, use the publisher-only signing tool:

```powershell
python scripts/sign_release.py C:\Releases\GetItTaxed `
  --key-file D:\Private\get-it-taxed-release-key.pem `
  --output C:\Releases\GetItTaxed-0.2.0.gitu `
  --download-url https://your-publisher-host/GetItTaxed-0.2.0.gitu `
  --feed C:\Releases\stable.json
```

The example URL is a placeholder for a host you control. Publish the exact package at that URL and publish `stable.json`; set the feed's actual HTTPS address in the application. The signer checks the build manifest, the embedded public key and every application byte before signing. It prints only package metadata and hashes. The private key never goes into the generated package or feed. Validate the downloaded package before announcing it.

An ordinary signed application update replaces the `app` directory. The small startup/recovery launcher lives outside that directory. A launcher protocol upgrade requires a tested new installer, which is an intentional compatibility boundary. Windows-native update regression checks exercise healthy activation, rollback, broken engine startup, changed staged files and recovery after interrupted directory moves.

Version 0.1.0 does not ship a configured public update feed. Signed offline package import works immediately; online update distribution becomes available when the publisher supplies a signed feed and hosts its corresponding update packages. This is separate from the public installer/portable download release.
