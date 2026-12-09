# Portable desktop

This is the Avalonia desktop for native Linux and macOS packages. The existing Windows WPF project remains available. Both use the same `EngineClient` transport, version identity and private audit engine. The portable project also builds for Windows; that build is not a substitute for a native installation acceptance result.

Avalonia, Fluent and the bundled Inter font are pinned to 12.2.0. NuGet package content hashes are retained in `packages.lock.json`. This project uses the free Avalonia packages, without an XPF dependency.

## Functional pages

| Page | Engine-backed controls |
| --- | --- |
| Audit | Current master/source/output selection, optional reviewed plan, start, cancel, resume, offline demonstration, configured-model acceptance sample, live progress and model-switch navigation |
| History | Saved outcomes, branch reports, output folders, issues, resume/cancel, diagnostic export and explicit same-scope accepted-baseline comparison |
| Providers | Multiple profiles, protected credential input, secure-store status/unlock, six protocols, custom model/endpoint, agent roles, token-limit dialect, capability/reasoning/temperature controls, catalogue and capability discovery, connection tests |
| Local models | Official runtime installation, verified custom download, archive import, start/stop, model download, GGUF import, model use/deletion, cancellation, measured hardware/model recommendations |
| Runtime | Offline/local/online policy, remote-AI consent, automatic/manual workers, task/run deadlines, call/token budgets and measured resource guidance |
| Audit memory | Learning switches, historical evidence import, pending review, approval, company mappings, semantic corrections, invalidation, global promotion, backup/import and deletion |
| Updates | Publisher URL/key, online check/download, offline signed-package inspection, idle activation/restart, rollback, explicit automatic check/download preferences |

Advanced provider extensions use recursive **typed fields** and current-request input bindings. They do not require a JSON editor. Read-only JSON panels expose full diagnostic detail without turning normal operation into code configuration.

## Build

The project declares all six runtime identifiers. Restore that complete set without `-r`, then publish one already-restored target:

```sh
dotnet restore desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj --locked-mode -p:SelfContained=true
dotnet publish desktop/GetItTaxed.CrossPlatform/GetItTaxed.CrossPlatform.csproj -c Release -r linux-x64 --self-contained true --no-restore -p:Version=0.3.0 -o artifacts/desktop-linux-x64
```

Passing a single `-r` during locked restore changes NuGet's runtime set and is intentionally rejected. The native packager selects the desired target only at publish time.

The installed POSIX layout is `root/app/GetItTaxed.Desktop`, `root/app/engine/runtime/bin/python3.12` and `root/app/engine/getittaxed`. The stable `root/GetItTaxed` launcher owns update activation/recovery. The Python package is exposed by the packager's `.pth`; the desktop starts the interpreter with the engine directory as its working directory. Windows continues to use its bundled `engine/python.exe`.

User data is separate: `%LOCALAPPDATA%/GetItTaxed` on Windows, `~/Library/Application Support/GetItTaxed` on macOS, and `$XDG_DATA_HOME/GetItTaxed` or `~/.local/share/GetItTaxed` on Linux. Credentials use the engine's native protected store; a locked or unavailable store is displayed explicitly, with no plaintext fallback.

## Executable acceptance and boundaries

`--smoke-test` opens a real native window and performs an installed-engine/version handshake. `--integration-test NEW_DIRECTORY` additionally executes the real offline two-branch demonstration and drives the ordinary form handlers using synthetic inputs. It verifies settings-file persistence, custom-provider mappings, credential-draft retention, hardware/local-model read paths, historical memory approval/invalidation/correction, saved report selection, concurrent-save rejection and stale-audit-response isolation. It writes `desktop-integration.json`; the external workbook oracle independently checks the saved financial outputs.

The separate `GetItTaxed.CrossPlatform.Tests` executable uses Avalonia's headless test platform and a real engine process. Set `GETITTAXED_PYTHON` and `GETITTAXED_ENGINE_DIR` explicitly, then run it with a fresh output directory. Its independent Python observer checks that memory retrieval produces no hints before approval, eligible hints after approval, no hints after invalidation, and no company leakage. The receipt explicitly records `native_window_acceptance: false`. This harness is useful where display sockets are unavailable; it does not replace native Linux/macOS/Windows CI.

Neither form test is live-model financial acceptance. The installed managed-runtime, protected-credential, signed-update and recovery gates exercise those features separately. Actual supported platforms depend on their passing native release gates. A historical example's approval is user trust in its guidance, not a certificate of financial correctness.

The UI rejects overlapping complete-settings writes, discards discovery/connection results when their profile changes, correlates update inspection with the selected package, and binds audit status responses to the current run and engine instance. Saved automatic update preferences perform checks at most every six hours in online/idle mode; activation always remains a separate user action.

Primary framework documentation: [C# UI construction](https://docs.avaloniaui.net/docs/how-to/coded-ui-how-to), [native file selection](https://docs.avaloniaui.net/docs/services/storage/storage-provider), and [headless testing](https://docs.avaloniaui.net/docs/testing/setting-up-the-headless-platform).
