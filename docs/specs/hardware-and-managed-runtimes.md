# Hardware guidance and optional managed local inference

This document describes executable behavior in the 0.3.0 candidate. Native
release acceptance is established separately by the corresponding CI receipts;
structural archive checks alone do not prove that a runtime or a model executed.

## User choice and network policy

Provider profiles remain independent of the optional local model manager. Anna
can select a supported protocol, a custom declarative JSON transport, a model
identifier, credentials and a local, office-server, VPS or hosted endpoint.
Installing Ollama or choosing any particular weights is not required. The model
manager never substitutes a hosted model for a local model that cannot run.

`models.local.*` operates on a numeric loopback HTTP endpoint. Runtime and model
downloads require the saved online network policy. Imported archives and GGUF
files, an installed runtime and local inference work under the offline policy.
Redirects are checked individually, HTTPS downloads cannot downgrade to HTTP,
and the managed server receives `OLLAMA_NO_CLOUD=1`. Application cloud credentials
and proxy secrets are not passed to its environment.

Installing, importing, starting, stopping, assigning and deleting local models
are real manager operations. Long provisioning jobs have persistent status,
progress, cancellation and explicit interrupted/failed outcomes. The parent
application owns the inference process, including when an audit worker is
cancelled. Active audits block managed-runtime mutations. Read-only hardware and
recommendation requests run outside the audit ownership lock.

Managed startup has a saved timeout, configurable in both desktop interfaces
from 1 to 300 seconds with a 60-second default. Integrity checks, native
validation and vendor hardware initialization consume that same bounded time.
Automatic startup also respects the audit's actual remaining deadline. A
timeout produces a failed operation with measured progress and owned-process
cleanup; it does not reset financial budgets, select another model or infer
that reported GPU hardware provides verified acceleration.

## Hardware observations

`hardware.discover` calls `discover_hardware(application_data_directory)`.
Observations include sources and unknown values; a missing driver query does not
mean that no GPU exists.

| Resource | Observation method | Deliberate limit |
| --- | --- | --- |
| CPU | OS logical CPU count, affinity and accessible Linux cgroup quotas/cpusets; returned OS processor identity/features | A processor name does not prove a specific acceleration capability |
| RAM | Windows `GlobalMemoryStatusEx`; Linux memory and accessible cgroup hierarchy; macOS `hw.memsize` and `vm_stat` | macOS available RAM uses observed free pages as a conservative lower bound, without inventing reclaimable memory |
| Storage | Actual free/total bytes on the application-data volume | Other mounted volumes are not assumed to be available |
| Windows GPU | Native DXGI adapter enumeration in a bounded subprocess | Dedicated/shared capacity is recorded; free VRAM remains unknown unless returned by a vendor query |
| Linux GPU | DRM device/driver identity and available kernel VRAM usage counters | Driver presence or `/dev/kfd` access does not prove inference compatibility |
| macOS GPU | Native Metal device enumeration and bounded `system_profiler` metadata | Unified memory and recommended working sets are distinct from dedicated/free VRAM |
| NVIDIA telemetry | Fixed, read-only `nvidia-smi` query when available | Returned `N/A` stays unknown; no model support is inferred from the GPU name |

Native driver calls run in disposable subprocesses. Vendor commands use fixed
argument arrays, no shell, a time limit and an output limit. The hardware result
sets `inference_verified: false`; it is not a GPU benchmark.

`runtime.recommendations` retains the existing CPU/RAM worker recommendation
schema. Automatic selection applies to a new run's committed execution settings.
Manual worker counts remain user choices; resume and active model switching do
not silently replace the existing run's resource budget.

### Platform prerequisite observations (0.4.0 development)

`hardware.discover.platform_support` adds a readable summary to both desktop
interfaces and preserves the detailed observations in their hardware panels.
It observes the native processor separately from the running process, reports
whether a native application payload is implemented, and always leaves
`execution_verified` false. It does not change settings, select a foreign
payload, install dependencies, or make network requests.

On Linux, this field reads distribution identity as bounded data, observes
glibc's reported version or an actually mapped musl loader, and tests loading
the documented X11 libraries (`libX11.so.6`, `libICE.so.6`, `libSM.so.6`, and
`libfontconfig.so.1`) in a separate process with a five-second timeout and an
8 KiB output limit. A missing library is reported explicitly; a failed,
incomplete, or timed-out probe remains unknown. Distribution names are
informational and never stand in for an ABI check. A musl environment cannot
claim compatibility with the current glibc packages.

The probe reports display configuration as an observation, without attempting
to connect to it. An unset `DISPLAY` does not mark a processor or operating
system unsupported. Even when all four libraries load, the response explicitly
leaves the package's complete minimum-version requirements and actual launch
unverified. Neither GPU discovery nor these prerequisites establish successful
inference or financial acceptance.

ARM32, big-endian ARM, and RISC-V executable identities are now distinguishable
from an unknown processor. They do not gain native packages by being detected.
ELF identity checks bind the instruction set, class, and byte order; big-endian
images cannot pass as supported little-endian Linux packages. The experimental
RV64ILP32 ABI is explicitly unsupported rather than being misidentified as RV32.
The implemented application target set remains Windows x86/x64/ARM64, Linux
x64/ARM64, and macOS x64/ARM64. In particular, native Linux x86, ARM32, RISC-V,
and native ChromeOS acceptance remain separate work requiring actual packages
and execution evidence.

## Model resource recommendations

`models.local.recommendations` reads the configured server's actual `/api/tags`
and `/api/ps`, then calls `recommend_local_models`. It does not start a server,
download weights, select a profile or alter settings. The response includes
`manual_override: true`, `settings_changed: false`, issues and completeness.

For a returned positive model size, the advisory estimate is:

`ceil(model_size_bytes × 5 / 4) + 512 MiB`

The host estimate reserves 1 GiB of observed available RAM. A single measured
GPU reserves 512 MiB of its reported available VRAM. Separate GPUs are not added
together, and unified GPU memory is not added to system RAM. Unreported sizes,
future context/KV-cache demand, runtime compatibility and audit reasoning quality
remain explicitly unknown. Names and parameter-count labels do not invent sizes.

The ranking considers an actually loaded matching digest first, then estimated
single-device or host fit, then lower memory demand. Loaded-model metadata
retains the runtime's returned context and allocation values. The user must still
select and apply a model. An installed model's existing bytes are not incorrectly
treated as a new download; optional not-yet-installed metadata also checks free
storage. The recommendation does not certify that the suggested model can
interpret a financial audit correctly.

## Native runtime selection and archive admission

The measured native OS/processor selects exactly one official archive:

| Platform | Official asset name |
| --- | --- |
| Windows x64 | `ollama-windows-amd64.zip` |
| Windows ARM64 | `ollama-windows-arm64.zip` |
| Linux x64 | `ollama-linux-amd64.tar.zst` |
| Linux ARM64 | `ollama-linux-arm64.tar.zst` |
| macOS x64 / ARM64 | `ollama-darwin.tgz` |

Unknown, missing or ambiguous architecture assets fail explicitly. The automatic
macOS source currently requires macOS 14 or newer. The user can instead import a
verified compatible standalone archive or use an independently managed endpoint.

The manager takes an owned snapshot while hashing the input and extracts that
same handle. Replacing the original path cannot replace admitted bytes. ZIP,
TAR, TGZ/TAR.GZ and TAR.ZST extraction is bounded. Zstandard is bundled, so Anna
does not install a separate decompressor.

No filesystem symlink, device, special entry, ownership or privileged mode is
applied. Safe TAR file-link chains resolve only to regular files within the same
archive and are materialized as regular hash-recorded files. Dangling, escaping,
cyclic and directory links fail. Case aliases and file/directory conflicts fail;
identical repeated directory headers are allowed. Helper executable permissions
are preserved, including `llama-server` and `llama-quantize`.

The manager validates PE, ELF or Mach-O images against the selected native OS and
architecture before activation and again before startup. Every installed file is
hash-checked before launch. The macOS entrypoint explicitly requests its measured
native slice, including when a parent process is translated.

### Reviewed official macOS universal layout

The complete v0.40.21 `ollama-darwin.tgz` has SHA-256:

`f6eb3742fafa6ed9bfe337ddcb8047a4fc369bb75f4eb4097761624e19c012ac`

It intentionally contains universal entrypoints, x64 CPU plugins and optional
MLX variants with different supported architectures. All authenticated files are
retained. The exact reviewed archive can retain the known optional foreign
libraries; an unknown archive cannot inherit that allowance. The native
entrypoint, native Mach-O slices and declared native loader references must still
resolve to authenticated matching package files or explicit system libraries.

The published build source shows ARM64 GGML statically linked with embedded
Metal, x64 CPU plugins built as shared libraries, and runtime MLX variant loading.
The retained archive was structurally inspected: 42 image files, 10 ARM64-capable
images with 65 loader references, and 38 x64-capable images with 173 loader
references. These counts establish file/loader inspection only. Native macOS
lifecycle and generation are required separately.

## Executable acceptance gates

`scripts/verify_managed_runtime_posix.py --data-dir <new-test-directory> --evidence <receipt.json>`

The POSIX gate downloads and verifies the actual official runtime through the
manager, checks real server version and empty isolated model inventory, stops and
reopens the manager, imports a pinned public GGUF, lists and selects it, performs
one actual structured JSON request through `ProviderGateway`, measures the live
native GGUF runner, deletes the test model and its blob, and verifies shutdown
and closed loopback ports. Test data is removed; the receipt remains outside it.

The test-only model is Qwen's Qwen3-0.6B Q8_0 GGUF at revision
`23749fefcc72300e3a2ad315e1317431b06b590a`, SHA-256
`9465e63a22add5354d9bb4b99e90117043c7124007664907259bd16d043bb031`.
This identity is confined to the acceptance script and is not an application
default. Its deliberately small CPU test context does not establish full-audit
quality or GPU optimization. After the explicit downloads, the application
policy is offline and only loopback model requests are made.

Linux process measurement uses the actual `/proc/PID/exe` executable identity,
inode and bytes, plus parent/child observations. macOS uses the actual libproc
`PROC_PIDARCHINFO` result and executable path, not the available slices in a file
alone. That private Apple flavor is version-dependent; unavailable or incomplete
results fail native acceptance instead of guessing. Unknown and emulated
processes cannot pass the native gate.

The separate Windows lifecycle gate continues to distinguish server startup
from model inference. Unit tests use explicitly synthetic archive metadata,
local protocol fixtures or compiled fixture servers and are not represented as
real-model quality evidence.

## Primary implementation references

- [Ollama Linux installation](https://docs.ollama.com/linux)
- [Ollama macOS requirements](https://docs.ollama.com/macos)
- [Ollama loaded-model metadata](https://docs.ollama.com/api/ps)
- [Official macOS build script](https://github.com/ollama/ollama/blob/v0.40.21/scripts/build_darwin.sh)
- [Official GGML platform build settings](https://github.com/ollama/ollama/blob/v0.40.21/cmake/local.cmake)
- [Official MLX dynamic loading](https://github.com/ollama/ollama/blob/v0.40.21/mlx/dynamic.go)
- [Microsoft DXGI adapter fields](https://learn.microsoft.com/en-us/windows/win32/api/dxgi/ns-dxgi-dxgi_adapter_desc)
- [Apple unified-memory semantics](https://developer.apple.com/documentation/metal/mtldevice/hasunifiedmemory)
- [Linux AMDGPU memory metadata](https://www.kernel.org/doc/html/latest/gpu/amdgpu/driver-misc.html)
- [NVIDIA read-only management queries](https://docs.nvidia.com/deploy/nvidia-smi/index.html)
- [Linux process filesystem](https://docs.kernel.org/filesystems/proc.html)
- [Avalonia supported platforms and Linux desktop libraries](https://docs.avaloniaui.net/docs/supported-platforms)
- [.NET 10 supported operating systems and architectures](https://github.com/dotnet/core/blob/main/release-notes/10.0/supported-os.md)
- [RISC-V ELF ABI, including RV64ILP32](https://github.com/riscv-non-isa/riscv-elf-psabi-doc/blob/master/riscv-elf.adoc)
- [Apple process architecture structure/flavor](https://github.com/apple/darwin-xnu/blob/main/bsd/sys/proc_info.h)
- [Apple libproc implementation](https://github.com/apple-oss-distributions/xnu/blob/main/libsyscall/wrappers/libproc/libproc.c)
