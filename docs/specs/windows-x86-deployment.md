# Windows x86 deployment and evidence boundaries

## Candidate implementation

The 0.4.0 candidate adds `win-x86` to the installed payload identities, native
binary validation, WPF build, startup/recovery launcher, Windows installers,
signed update construction and public delivery verification. This extends the
original six target implementation. An acceptance receipt must still show which
operating system and process actually ran it.

The universal Windows installer contains an optional x86 payload alongside x64
and ARM64. With all three included, automatic selection chooses x86 on a 32-bit
Windows OS, x64 on x64 Windows and ARM64 on ARM64 Windows. Anna can explicitly
select the x86 application on x64 Windows; this is recorded as WOW64 compatibility.
The existing optional x64-on-ARM64 path retains its separate emulation evidence.
The new x86 payload is not enabled on ARM64 merely because Windows might emulate
it. Foreign or unavailable choices produce a specific explanation.

Installer architecture choices concern executable compatibility. They do not
restrict model identifiers, providers, endpoints, templates, financial rules or
manual resource settings. Source changes and model changes retain their existing
dynamic behavior. No release-lock or filesystem-immutability mechanism is added.

## Private runtimes and dependencies

The WPF application is self-contained for `win-x86`. The startup component is
compiled explicitly for x86 against the Windows .NET Framework. The private
Python runtime is the official CPython 3.12.10 Windows 32-bit embeddable archive;
its SHA-256 is pinned in the build metadata and checked before extraction.
The [official Python release](https://www.python.org/downloads/release/python-31210/)
lists the archive and its SPDX digest. This is the same pinned Python maintenance
line used by the existing Windows targets; a pin is not a claim that no newer
Python security source release exists.

The new source index uses Python's SQLite library. The x86 dependency selector
retains every pinned runtime requirement except the legacy DuckDB reader, which
has no matching vendor wheel. The original six payloads retain that reader for
previously captured DuckDB-backed runs. Accessing such a legacy run from a package
without the reader produces an explicit error. It does not silently re-plan an
old audit, reset its attempts or substitute a new source population. New SQLite
audits and provider-independent memory remain usable without DuckDB.

The build checks the complete native dependency population, imports core readers
and cryptography, verifies SQLite operation, measures loaded Microsoft runtime
libraries, and confirms that required DLLs came from the private engine directory.
The build packages Microsoft's matching redistributable DLLs instead of relying
on the build machine's installation.

## What has actually been checked

The downloaded official Python archive and all selected binary wheels passed
static dependency preflight. Forty-one actual PE files across nineteen downloaded
archives had machine identifier `0x014c`; no foreign native component was admitted.
The dependency receipt is
[windows-x86-dependency-preflight.json](../validation/windows-x86-dependency-preflight.json).
That receipt deliberately marks execution and installation as untested.

The executable regression suite checks exact x86 payload identity, rejection of
mixed native binaries, explicit compatibility opt-in, architecture-specific
update selection and journalling, complete five-platform Windows/Linux publication
with its separately signed legacy envelope, and backward verification of the
released six-platform 0.3.0 history. Synthetic PE fixtures
test rejection paths; they do not prove a real desktop can run.

The Windows CI matrix now has a third Windows job: a real x86 Python process on
the x64 hosted runner. Its gates exercise the actual packaged desktop/interpreter,
installer, independent demonstration-workbook oracle, credentials, update and
rollback. The universal-installer matrix adds an explicit x64-to-x86 migration
case with preserved private data. Published-delivery verification records the
same process/OS distinction. Only successful job receipts can establish these
execution results; adding the jobs is not itself a pass.

There is no native 32-bit Windows runner in the current hosted matrix. Installation
and operation on such an OS therefore require a separate real-machine acceptance
run. WOW64 results must never be renamed as native 32-bit OS acceptance. A 32-bit
process also has a smaller address space; a successful small audit is not evidence
that it can hold an arbitrarily large source inventory or model.

## Local model lifecycle on an x64 computer

An x86 Get It Taxed controller on x64 Windows can manage the matching native x64
inference runtime. The optional CI gate measures both identities: the controller
is x86 under WOW64, while the actual server/runner and their native binaries must
be x64. This is not a native 32-bit inference runtime and does not establish local
model support on a 32-bit Windows OS. Provider profiles, hosted inference and
authorized LAN/VPS endpoints retain their existing configurable protocols.

On WOW64, reading a native `System32` executable through an ordinary path may
silently access a different 32-bit file. The process verifier uses Windows'
documented `Sysnative` alias for those specific native file reads and for launching
native PowerShell. It retains the canonical path for the native child process,
does not disable process-wide redirection, and separately checks process identity,
file hashes and Microsoft signature evidence. This follows Microsoft's
[file-system redirector documentation](https://learn.microsoft.com/en-us/windows/win32/winprog64/file-system-redirector).

## Remaining platform limits

This change does not add Linux x86, ARM32, RISC-V or native ChromeOS packages.
The .NET, desktop framework, private interpreter and native-library release
populations must all match before another payload can be declared. Running the
Linux package inside ChromeOS's Linux environment is a container deployment;
it must not be described as a native ChromeOS installer.

The signed application update target stays `win-x86` for an installed x86 payload,
even on an x64 computer. Architecture changes use the appropriate installer and
its private-data preservation checks. Package signatures and file hashes protect
downloaded bytes; the GitHub release remains governed by the user's decision to
leave immutable releases disabled.

## Real upgrades from previously published clients

`packaging/published-clients.json` records actual prior portable identities. Its
0.3.0 entries are checked against the exact committed build-provenance bytes and
the complete six-platform portable population. The workflow derives its cases
from this registry instead of leaving a stale list of old Windows versions in
each release job. The current Windows/Linux scope requires six real prior-client
upgrade cases: the original 0.1.0/0.2.0 Windows x64 clients, then Windows x64/ARM64
and Linux x64/ARM64 from 0.3.0. Original Apple metadata remains fully verifiable
as historical evidence, but Apple upgrade cases are outside this publication
scope. There is no invented old x86 release.

The newer cross-platform gate uses the actual published private interpreter to
authenticate the production-signed update, stage it and activate it through the
original independent recovery component. It observes the old version, unchanged
version while staged, new version after activation, old version after rollback,
and new version after reactivation. Protected credentials, provider choices,
verified tasks and their original attempt counts, approved audit-memory bytes,
and the original DuckDB source-record populations are checked throughout. The
upgraded native desktop also runs the independent two-branch workbook oracle.
Linux/macOS use isolated native keyring fixtures containing synthetic credentials.
No production publisher key or application bytes are replaced with a test key.

The publication collector requires the exact historical receipt population and
binds each receipt to both the old portable hash and the current signed package
hash. The public delivery workflow subsequently exercises the actual old native
clients against the activated public feed. These are required jobs and rejection
tests; successful native execution must still be established by the corresponding
CI receipts before the candidate is described as accepted.
