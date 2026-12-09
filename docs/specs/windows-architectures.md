# Windows architecture packaging and acceptance

## Payload identity

The build exposes two target payloads: `win-x64` and `win-arm64`. Each has its own self-contained .NET desktop, native Python interpreter, native extension wheels, launcher, manifest and immutable `app/engine/getittaxed/release-platform.txt` marker. The signed manifest covers that marker and every application byte. An architecture choice is a choice among these tested payloads; the installer does not claim x86, ARM32, RISC-V or another operating system as supported.

`packaging/build.ps1 -Architecture x64|arm64` defaults to x64 for existing build callers. It emits `GetItTaxed-VERSION-Windows-ARCH.zip` and `GetItTaxed-VERSION-Windows-ARCH-Setup.exe`. The separate universal installer packages the exact tested x64 and ARM64 payloads, selects from the native operating-system architecture and offers only its explicitly supported choices. Updates remain within the installed payload architecture; an architecture migration uses the installer.

Native ARM64 uses an explicitly ARM64 launcher compiled with SDK Roslyn against .NET Framework 4.8.1. A bare AnyCPU launcher is not sufficient evidence: [Microsoft documents that AnyCPU Framework applications can default to x64 emulation](https://devblogs.microsoft.com/visualstudio/how-to-run-net-apps-natively-on-arm64-devices/). The ARM64 installer requires Windows 11 build 22621 or later and Framework 4.8.1. The existing x64 launcher compiler path remains available for the established x64 installation boundary.

## Runtime provenance

`packaging/windows-runtimes.json` pins the same Python 3.12.10 interpreter version for both architectures. Python's official SPDX documents publish the archive hashes:

| Target | Official archive | SHA-256 |
| --- | --- | --- |
| x64 | [python-3.12.10-embed-amd64.zip](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip.spdx.json) | `4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3` |
| ARM64 | [python-3.12.10-embed-arm64.zip](https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-arm64.zip.spdx.json) | `3065efc3d382d1cda66757ac71ade11904fa6e350f5a97eb74811acd71ba5532` |

The existing pinned DuckDB 1.4.3, lxml 6.0.2 and cryptography 46.0.3 releases publish compatible native Windows ARM64 wheels; openpyxl, pypdf and httpx publish architecture-neutral wheels. Relevant publisher listings are [DuckDB](https://pypi.org/project/duckdb/1.4.3/#files), [lxml](https://pypi.org/project/lxml/6.0.2/#files) and [cryptography](https://pypi.org/project/cryptography/46.0.3/#files). The full binary-only Windows ARM64 dependency resolution was exercised, including cffi and transitive dependencies. The build always passes explicit Python version, ABI, implementation and wheel-platform arguments, then records actual dependency URLs and hashes in `python-dependency-install.json`.

The desktop publishes with `win-x64` or `win-arm64`; [Microsoft distributes the .NET 10 Desktop Runtime for both](https://dotnet.microsoft.com/en-us/download/dotnet/10.0). The native CI interpreter is also selected explicitly. The [GitHub Python versions manifest](https://github.com/actions/python-versions/blob/main/versions-manifest.json) includes a Windows ARM64 Python 3.12.10 build, and setup-python v5 declares ARM64 as an accepted architecture.

## Local C++ runtime completeness

DuckDB's Windows extension imports Microsoft's C++ runtime. A developer image already containing it cannot prove that a new user's installation is self-contained. The build therefore copies architecture-matching DLLs from the installed Visual Studio redistributable CRT directory into the bundled engine. It requires Windows Authenticode status `Valid`, exactly one Microsoft Corporation organization attribute, and either of the two observed Microsoft signing common names: Microsoft Corporation or Microsoft Windows Software Compatibility Publisher. X.500 attributes are parsed directly; a similar-looking subject string cannot establish the publisher. Microsoft company/version metadata and matching PE machine headers remain separate checks. The build records exact hashes, versions and publisher identity in `BUNDLED-WINDOWS-RUNTIME.json`. Microsoft documents the applicable [redistributable runtime families and dependencies](https://learn.microsoft.com/en-us/cpp/windows/determining-which-dlls-to-redistribute).

One reviewed Visual Studio ARM64 CRT directory also contains an unused x64 `vcruntime140_1.dll`. Its hash and observed source evidence are pinned separately from the Python runtime exception below. The preflight checks every direct and delayed CRT import; copying additionally requires import inspection of the complete packaged executable population. Only the exact, unreferenced foreign helper can be omitted. Unknown or changed bytes and any importer fail the build. Every authenticated native CRT file remains included. Sources are held read-only during authentication and copied only after their hashes are checked again; the complete selection and exclusion evidence is retained.

The official Python 3.12.10 ARM64 ZIP also contains an x64 `vcruntime140_1.dll` extra. Its exact SHA-256 is recorded in the runtime metadata. `prepare-runtime` may remove only that reviewed file, only if its bytes still match, and only after checking both direct and delayed import tables of every bundled engine executable, DLL and extension. A referenced or changed foreign file fails the build. Matching Microsoft CRT files are bundled separately. This does not excuse a foreign-architecture executable dependency.

## Acceptance gates

`scripts/windows_runtime.py` checks the complete packaged binary population. Native PE components must match the selected architecture. Architecture-neutral .NET libraries are admitted only when their CLR flags substantiate portable IL without a 32-bit requirement or native image; resource-only files are classified separately. A purported portable launcher cannot pass this exception: the launcher and desktop executable must carry the actual target machine identity.

On a native Windows runner, the same tool starts the actual bundled Python interpreter and launcher. Windows process APIs must report matching native and process architectures with no emulation. The interpreter imports DuckDB, lxml, cryptography and cffi and executes a small DuckDB query. Loaded `MSVCP140.dll` and `VCRUNTIME140.dll` must come from the bundled engine directory. The launcher writes its independently measured architecture diagnostic. These checks run again against the installed payload.

The build also retains its bundled and installed engine checks, WPF-to-engine integration audit, independent workbook oracle and native update-recovery cases. A cross-build, a downloaded wheel or a synthetic PE test is structural evidence only; none produces a native execution acceptance receipt.

Explicit x64-on-ARM64 compatibility verification uses `verify --allow-emulation`. Only that specific architecture pairing is permitted. Its receipt says `native_execution: false` and `execution_mode: emulated_compatibility`; an installed WPF audit must still pass before the universal installer exposes that optional compatibility choice. Default build and architecture verification remain native-only.

The optional managed Ollama installer independently selects the release asset matching the measured native Windows OS. On ARM64 it selects the official ARM64 asset even when the desktop runs under x64 emulation. Import and startup inspect the actual executable/library PE headers, reject foreign architectures and retain the prior installation after a failed import. This does not lock provider configuration or model weights to Ollama; other local and hosted endpoints remain user configurable.

The native build exports `native-architecture.json`, `installed-native-architecture.json`, `runtime-preparation.json` and `python-dependency-install.json` alongside the ordinary audit and update evidence. Actual successful Windows workflow receipts establish release acceptance; local structural checks do not substitute for them.
