# Cross-platform deployment and update contract

This extends the Windows requirements without removing the existing audit,
verification, memory, provider freedom, security or bounded repair contracts.
Implementation and native execution evidence are separate release gates.

## Targets and user control

The six native payloads retained from 0.3.0 are `win-x64`, `win-arm64`,
`linux-x64`, `linux-arm64`, `osx-x64` and `osx-arm64`. Version 0.4.0 also adds
`win-x86`, whose installed desktop and private engine are measured as 32-bit
processes under WOW64 on x64 Windows. This is not a native 32-bit OS test.
Its retained-history boundary and preflight are specified in
[Windows architectures](windows-architectures.md); incompatible old DuckDB
history cannot be silently made unreadable by an architecture change.
A detected machine is not automatically a supported target. Linux x86,
ARM32, RISC-V, ChromeOS without a compatible Linux environment,
unlisted Linux distributions and future operating systems require their own
dependencies and execution evidence. They must never receive a mislabeled
package. Windows keeps its existing working WPF interface while the full
Avalonia interface is verified on macOS and Linux.

Recommendations use measured CPU, RAM, storage, GPU/VRAM and actual available
model metadata. Unknown measurements remain unknown. Anna can accept a
recommendation or choose another compatible configuration. No company, model,
provider or business calculation becomes a fixed application default.

## Installation layout

Windows retains the established launcher and private embedded runtime layout.
POSIX installations contain `app/GetItTaxed.Desktop`,
`app/engine/runtime/bin/python3.12` and `app/engine/getittaxed/`.
The separate stable `GetItTaxed` startup component and `bootstrap/` runtime
remain outside the replaceable `app/` directory so a broken new application or
engine can be recovered. The macOS bundle wraps this layout rather than
changing the engine protocol. Runtime archives are publisher hash pinned;
safe internal runtime links become regular files before signing.

Per-user data is separate from application binaries: Windows LocalAppData,
macOS Application Support and Linux XDG_DATA_HOME (or ~/.local/share).
Credentials use Windows DPAPI, macOS Keychain or Linux Secret Service. A locked
or missing credential service is reported explicitly; packaged applications
must never silently fall back to plaintext or ephemeral credential storage.
Portable knowledge export/import remains independent of provider credentials.

## Update identity and recovery

Updates follow the installed application's verified OS and architecture,
including an explicitly selected emulated installation. Native host detection
never authorizes a different architecture update. Each feed entry and archive
is publisher signed, and every file is hash checked before staging and again
before activation. The original four-field Windows x64 feed envelope remains
compatible with released 0.1/0.2 clients.

POSIX executable permissions are declared in the signed manifest. Archives
contain regular files only, with a complete population commitment, bounded
sizes, no path traversal and no foreign native runtime. The stable launcher
holds a process lock, performs crash-recoverable directory transitions, runs
the updated application health check and restores the prior installation on
failure. Updates cannot replace an application while an audit is active.
Offline imports and online downloads use the same verification and recovery.

## Acceptance gates

Every claimed native target must build its own self-contained desktop and
private engine, open the actual desktop, run a desktop-to-engine audit and
pass the independent output oracle. Native package identity, credential
persistence, model lifecycle, signed activation, rollback, failed-health
recovery and wrong-platform rejection require executable evidence.

Trusted Microsoft/Apple publisher certification requires the corresponding
external certificate and must not be confused with our Ed25519 update
signature. CI test counts do not establish complete financial acceptance of
Anna's actual master. The missing matching-period baseline and unsuccessful
local-model audit interpretations remain visible in validation receipts.

## Implementation ownership checkpoint

Root: binary identity, signed updates/recovery, distribution and native CI.
Desktop work: complete Avalonia controls and shared engine client portability.
Model work: hardware discovery/recommendations and native local runtime lifecycle.
Platform work: secure credential backends, pinned CPython and native packaging.
The previous Windows packaging correction and all live inference outcomes are
checkpointed independently before these extensions are merged.
