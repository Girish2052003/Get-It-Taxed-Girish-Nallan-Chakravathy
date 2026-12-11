# Bundled RAR decoder build checkpoint

`scripts/build_archive_decoder.py` builds and exercises the private decoder from
the exact reviewed upstream archive. Both established package builders invoke
it after copying the engine and before native population checks and signed
package manifests. There is no runtime downloader or system-PATH fallback.

The source package is
[`unrarsrc-7.3.2.tar.gz`](https://www.rarlab.com/rar/unrarsrc-7.3.2.tar.gz),
281,897 bytes, SHA-256
`f61a1160d6e2ebbda2ad353c8e82f62ab4312f97fde23c6c2c982d25e0014f99`.
Its actual `version.hpp` and executed banner identify **UnRAR 7.30 beta 2**,
dated 27 October 2026. The manifest distinguishes that upstream version from
the source-package identifier `7.3.2`; this is not described as a final 7.3.2
release.

The builder hashes a bounded source snapshot before using it, preflights the
complete archive member list, and writes only regular source files below a
fresh temporary build directory. It rejects links, escapes, case collisions,
special files and file-as-parent collisions. Linux uses the upstream Makefile
with explicit portable C++ flags. Windows reads the pinned project's finite
source-file inventory and compiles it with the matching installed MSVC developer
environment, static runtime and explicit x86/x64/ARM64 link identity; it does not
depend on the old upstream `v140_xp` project toolset.

The resulting private payload contains:

- `engine/tools/unrar` or `engine/tools/unrar.exe`;
- `engine/tools/UNRAR-LICENSE.txt`, the full upstream licence;
- `engine/tools/UNRAR-ACKNOWLEDGEMENTS.txt`, including the required Intel BSD
  notice and other upstream acknowledgements;
- `engine/tools/decoder.json`, schema version 1 with the exact binary hash,
  source hash/URL, package identifier, actual upstream version and target.

The full source licence permits redistribution of the decompressor inside
other software packages and retains its restriction against implementing a
RAR-compatible compressor. This change uses and distributes the unmodified
decompressor source for archive reading.

## Executed evidence

The final builder was executed on the matching Linux x64 process ABI using the
exact pinned source archive. It compiled the decoder, checked its ELF
architecture before execution, checked the actual help banner, and decoded
both members of the committed public ISC-licensed RAR5 fixture. `stest1.txt`
uses actual RAR5 compression; `stest2.txt` is the stored reference. Both were
2,048 bytes with SHA-256
`2eaebb4c18cdef7f20089f8a2fa3475bc59c2a193f66e2f1513609a4bef13e22`.
The machine-readable receipt is `archive-decoder-linux-x64.json` beside this
document. It records the exercised builder and binary hashes, observed ABI,
upstream banner, fixture hashes and elapsed build time.

The shared engine was also copied beside that fixed private tools directory
and exercised in a fresh process. `source_archives.members` returned both exact
member byte streams; `sources.index_sources` produced the archive plus two
text-only member sources, two text tables, no errors, and a passing independent
inventory-integrity check. The fixture contains numbered test lines, not
financial source data. Financial archive interpretation has separate shared
reader tests.

Six new build-admission tests passed. They cover changed source bytes before
compiler launch, hostile source members before any extraction, rejection of a
foreign native binary before execution, exact public fixture bytes, all three
finite MSVC target commands, and the explicit Windows x86 compatibility-host
distinction. Twenty-six existing POSIX/Windows packaging tests also passed.

```text
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_archive_decoder_build -q
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_posix_packaging engine.tests.test_windows_runtime_packaging -q
python scripts/build_archive_decoder.py --engine-dir <private-engine-dir> --platform linux-x64 --source-archive <pinned-source-archive> --evidence <build-receipt.json>
```

Windows x86/x64/ARM64 and Linux ARM64 compilation/execution still require their
native release jobs. The existing macOS and Linux ARM32 diagnostic recipes may
invoke the builder, but they are not added to the five current release targets.
Matching Linux ABI observations do not independently attest a physical host or
absence of a translation layer. No native Windows or installer acceptance is
inferred from this container run.
