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
