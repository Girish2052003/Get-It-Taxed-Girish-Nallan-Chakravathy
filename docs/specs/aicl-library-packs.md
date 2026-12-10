# Offline optional ML library packs

The application ships 45 portable algorithm implementations. Its 18 optional
adapters can also use libraries explicitly imported into the application data
directory. Importing a pack enables installed code; the capability orchestrator
still checks the task, model, training data and resource budget before choosing
an algorithm. A missing pack never triggers a package download or installation.

## Import in the installed application

The Learning controls in both desktop interfaces accept a local `.gitml` or
`.zip` archive and an optional expected SHA-256 value. The import action verifies
the archive and records its provenance. The runtime status action shows admitted
and invalid packs. The equivalent engine methods are:

```json
{"method":"intelligence.runtime.import","params":{"path":"/absolute/path/local-ml.gitml","sha256":"expected_archive_sha256"}}
```

```json
{"method":"intelligence.runtime.status","params":{}}
```

Omit `sha256` when no independently obtained commitment is available. Such an
import is recorded as `user_selected_local_archive`; it does not gain publisher
authentication. The supplied expected hash, when present, must match exactly.
Import checks run before a library is loaded. Missing paths raise
`FileNotFoundError` with a clear unavailable-file message.

Libraries are executable code chosen by the local OS user. Admission validates
content, confinement and runtime compatibility; it is not an antivirus scan or
a code-signing certificate. The same OS-user/data-directory trust boundary
applies to the imported code and the application that loads it. Libraries do not
replace the signed app payload.

## Build an archive from an installed private environment

Run `scripts/build_ml_library_pack.py` on the actual target OS, process
architecture and CPython major/minor. Prepare and review the private development
environment first. The builder does not download or install anything.

```sh
python scripts/build_ml_library_pack.py \
  --site-packages /absolute/path/private-environment/site-packages \
  --distribution lightgbm \
  --distribution scikit-learn \
  --output /absolute/path/local-ml.gitml
```

`--site-packages` and `--distribution` may be repeated. The builder resolves the
requested installed distributions' dependency closure, version constraints,
extras and environment markers from those directories. The development-only
builder uses the `packaging` module for dependency metadata. An explicitly
prepared directory can instead be packed with `--whole-directory`.

Distribution `RECORD` entries identify actual files. Outside-directory console
scripts, bytecode caches and automatic `.pth` startup hooks are omitted and the
omissions are recorded. Missing dependencies, conflicting bytes, links and
foreign native images stop the build. Source hashes are checked again while
writing the ZIP to catch concurrent changes. Existing output files are not
overwritten.

There is no universal binary pack. A Linux x64 pack cannot be imported into
Windows, ARM64 or x86. The same rule applies to a pack for another CPython ABI.
Each selected library must actually support the target and have all its native
runtime dependencies present. The bundled algorithms remain available on the
five supported installer targets even where a heavyweight optional library has
no compatible distribution.

## Manifest and storage

A pack is a ZIP containing `manifest.json` and exactly the regular files named
by `manifest.files`, under `site-packages/`. The manifest contract is:

```json
{
  "schema": 1,
  "kind": "get-it-taxed-ml-library-pack",
  "platform": "linux-x64",
  "python": {"implementation":"cpython","major":3,"minor":12,"abi":"cp312"},
  "files": {
    "example/__init__.py": {"sha256":"64_lowercase_hex_characters","bytes":123,"executable":false}
  },
  "distributions": [{"name":"example","version":"1.0"}]
}
```

The illustrated file/hash fields are schema examples, not an importable pack.
The builder populates measured process identity and real file commitments.
Accepted platform identifiers are `win-x86`, `win-x64`, `win-arm64`, `linux-x64`
and `linux-arm64`.

Admission rejects traversal, absolute paths, links/reparse points, special files,
case-colliding names, Windows reserved names, duplicate JSON keys, unexpected
archive members and executable startup hooks. Native PE/ELF headers must match
the process architecture. Tagged native extension names must match the Python
ABI, and ELF GLIBC requirements are checked against the host. Archive/member
sizes, available disk space, expansion limits and every SHA-256 are checked.

Admitted files live under
`<data_dir>/intelligence/runtimes/<archive_sha256>/site-packages`, alongside the
manifest and local receipt. Extraction is staged and atomically published only
after validation. `LibraryPacks.paths()` returns only validated roots; registry
discovery uses these without changing the desktop process's `sys.path`.

The learning worker appends admitted paths without running `site.addsitedir` or
`.pth` code. It disables bytecode writes so an imported pack does not grow a new
cache population. The worker restarts when its dependency roots change. A changed
pack is removed from the admitted roots and cannot be reused by the worker.

Large packs are not rehashed on every algorithm request. The service compares
the full directory/file population and inode, size, timestamps and mode
fingerprints. Unchanged fingerprints reuse a successful validation; changes
cause hash/native validation again or revoke admission. A second fingerprint
check rejects a pack that changes during hash verification. This is a local
integrity cache, not protection against an administrator or the same OS user
replacing the entire application and its receipts.

## Local neural model assets

Library packs supply code; neural model directories are separately selected via
`local_assets[algorithm_id]`. Neural adapters require local safetensors weights,
reject pickle-style weight files and never enable remote model code. Sentence
Transformer module lists accept an enumerated set of standard built-in modules
at the supported legacy and version-6 locations. Module paths must stay within
the configured asset directory.

Saved application configuration uses an asset object with `path`, an exact
`files` mapping from relative POSIX paths to SHA-256, and/or an aggregate `sha256`.
The underlying adapter also accepts an explicitly supplied absolute directory
string, which has the same unpinned provenance as a `path`-only object.
The aggregate is defined precisely as follows:

```python
import hashlib
import json
from pathlib import Path

root = Path("/absolute/path/model")
def sha256_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()

file_hashes = {p.relative_to(root).as_posix(): sha256_file(p)
               for p in root.rglob("*") if p.is_file()}
aggregate = hashlib.sha256(
    json.dumps(file_hashes, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    .encode("utf-8")
).hexdigest()
```

All regular files in the directory participate, including configurations and
tokenizer assets. Links are rejected. Supplied per-file or aggregate commitments
are enforced, with the same complete stat-fingerprint cache approach. An
unpinned directory is labelled `locally_provided_unpinned`; a successfully pinned
directory is labelled `content_hashes_verified`. Neither label asserts semantic
quality, language coverage or a publisher certificate.

## Recorded execution evidence

The [optional execution report](../validation/aicl-optional-runtime-0.5.0.md)
records real library calls for all 18 optional adapters and a native LightGBM
fit/predict cycle through a pack admitted by the clean application interpreter.
It states the tested platform, library versions and fixture limitations. These
checks demonstrate a usable optional runtime path without adding NumPy, Torch or
other heavyweight dependencies to every installer.
