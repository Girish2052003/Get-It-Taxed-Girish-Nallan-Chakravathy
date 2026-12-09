"""Extract a runtime from an already authenticated, owned snapshot.

Every installed entry is a regular file. POSIX archive file links may be
materialized only after their complete in-archive chain resolves to a regular
file. No external path, link, device, ownership or privileged mode is applied.
"""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import os
from pathlib import PurePosixPath
import shutil
import stat
import tarfile
import zipfile


class RuntimeArchiveError(ValueError):
    pass


MAX_BYTES = 16 * 1024 ** 3
MAX_FILE_BYTES = 8 * 1024 ** 3
MAX_ENTRIES = 100000
MAX_ZSTD_WINDOW_BYTES = 128 * 1024 ** 2


def _link_destination(member, target, *, hardlink):
    if not isinstance(target, str) or not target or "\\" in target or "\0" in target or target.startswith("/"):
        raise RuntimeArchiveError("The runtime archive contains an unsafe file link.")
    pieces = [] if hardlink else list(PurePosixPath(member).parent.parts)
    for part in PurePosixPath(target).parts:
        if part == ".":
            continue
        if part == "..":
            if not pieces:
                raise RuntimeArchiveError("A runtime archive file link escapes its package.")
            pieces.pop()
        else:
            pieces.append(part)
    if not pieces:
        raise RuntimeArchiveError("Runtime directory links are not supported.")
    return PurePosixPath(*pieces).as_posix()


def extract_runtime(snapshot, staging, safe_path, check_cancel):
    """Return hash-bound file records; never reopen the caller's source path."""
    records, by_name, links, seen = [], {}, {}, {}
    size = 0
    header_count, metadata_bytes = 0, 0
    decoding_errors = (tarfile.TarError, zipfile.BadZipFile, EOFError)

    class CheckedTarInfo(tarfile.TarInfo):
        def _proc_member(self, archive):
            nonlocal header_count, metadata_bytes
            check_cancel()
            header_count += 1
            if header_count > MAX_ENTRIES:
                raise RuntimeArchiveError("Runtime archive exceeds the header observation budget.")
            if self.type in {tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE,
                             tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK}:
                metadata_bytes += self.size
                if self.size > 1024**2 or metadata_bytes > 16 * 1024**2:
                    raise RuntimeArchiveError("Runtime archive metadata exceeds its extraction budget.")
            elif self.type not in {tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.LNKTYPE, tarfile.SYMTYPE, tarfile.DIRTYPE}:
                raise RuntimeArchiveError("Runtime archives cannot contain devices, sparse files or other special entries.")
            return super()._proc_member(archive)

    def admit(name, kind):
        if not isinstance(name, str) or len(name.encode("utf-8")) > 4096:
            raise RuntimeArchiveError("Runtime archive path exceeds its inspection budget.")
        path = safe_path(name)
        if not path.parts:
            raise RuntimeArchiveError("Runtime archive contains an empty path.")
        if len(path.parts) > 256:
            raise RuntimeArchiveError("Runtime archive path exceeds its depth budget.")
        # Track implicit parent directories too. This prevents a case-sensitive
        # import from becoming ambiguous when reused on a case-insensitive OS.
        for parent in reversed(path.parents):
            if not parent.parts:
                continue
            previous = seen.get(parent.as_posix().casefold())
            if previous and previous != (parent.as_posix(), "directory"):
                raise RuntimeArchiveError("Runtime archive contains conflicting parent paths.")
            if not previous and len(seen) >= MAX_ENTRIES:
                raise RuntimeArchiveError("Runtime archive exceeds the 100,000-entry extraction budget.")
            seen[parent.as_posix().casefold()] = (parent.as_posix(), "directory")
        key = path.as_posix().casefold()
        if key in seen:
            # TAR producers may repeat a directory header, including after a
            # child. Only the exact same directory spelling can be repeated.
            if kind == "directory" and seen[key] == (path.as_posix(), kind):
                return path
            raise RuntimeArchiveError("Runtime archive contains duplicate paths.")
        if len(seen) >= MAX_ENTRIES:
            raise RuntimeArchiveError("Runtime archive exceeds the 100,000-entry extraction budget.")
        seen[key] = (path.as_posix(), kind)
        return path

    def copy_file(relative, stream, length, mode, *, link=None):
        nonlocal size
        check_cancel()
        if type(length) is not int or length < 0 or length > MAX_FILE_BYTES or size + length > MAX_BYTES:
            raise RuntimeArchiveError("Runtime archive exceeds the extracted size limit.")
        if shutil.disk_usage(staging).free < length + 64 * 1024**2:
            raise RuntimeArchiveError("There is insufficient disk space to install this runtime.")
        destination = staging.joinpath(*relative.parts)
        destination.parent.mkdir(parents=True, exist_ok=True)
        digest, copied = hashlib.sha256(), 0
        with destination.open("xb") as output:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                check_cancel()
                copied += len(block)
                if copied > length:
                    raise RuntimeArchiveError("Runtime archive data exceeds its declared entry size.")
                digest.update(block)
                output.write(block)
        if copied != length:
            raise RuntimeArchiveError("Runtime archive contains truncated entry data.")
        executable = bool(mode & 0o111) or relative.name == "ollama"
        if os.name != "nt":
            destination.chmod(0o700 if executable else 0o600)
        record = {"path": relative.as_posix(), "sha256": digest.hexdigest(), "bytes": copied,
                  "executable": executable}
        if link is not None:
            record["materialized_archive_link"] = link
        records.append(record)
        by_name[relative.as_posix()] = record
        size += copied

    try:
        snapshot.seek(0)
        magic = snapshot.read(4)
        snapshot.seek(0)
        if magic[:2] == b"PK":
            with zipfile.ZipFile(snapshot) as archive:
                for entry in archive.infolist():
                    check_cancel()
                    relative = admit(entry.filename, "directory" if entry.is_dir() else "file")
                    mode = entry.external_attr >> 16
                    if stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in {0, stat.S_IFREG, stat.S_IFDIR}:
                        raise RuntimeArchiveError("ZIP runtimes may contain regular files and directories only.")
                    if entry.is_dir():
                        staging.joinpath(*relative.parts).mkdir(parents=True, exist_ok=True)
                        continue
                    with archive.open(entry) as stream:
                        copy_file(relative, stream, entry.file_size, mode)
        else:
            with ExitStack() as stack:
                stream = snapshot
                if magic == b"\x28\xb5\x2f\xfd":
                    try:
                        import zstandard
                    except ImportError as exc:
                        raise RuntimeArchiveError("This application is missing its bundled Zstandard archive decoder.") from exc
                    decoding_errors += (zstandard.ZstdError,)
                    # The pinned 0.26 C backend passes this value directly to
                    # ZSTD_DCtx_setMaxWindowSize, in bytes. Older API prose says
                    # KiB; using 128*1024 rejected ordinary >128KiB frames.
                    # Keep an explicit 128MiB allocation bound for every frame.
                    # https://github.com/indygreg/python-zstandard/blob/0.26.0/c-ext/decompressor.c
                    frame = zstandard.get_frame_parameters(snapshot.read(18))
                    snapshot.seek(0)
                    if frame.window_size > MAX_ZSTD_WINDOW_BYTES:
                        raise RuntimeArchiveError("The runtime Zstandard frame exceeds the 128 MiB decoder window limit.")
                    stream = stack.enter_context(zstandard.ZstdDecompressor(max_window_size=MAX_ZSTD_WINDOW_BYTES).stream_reader(snapshot, closefd=False))
                archive = stack.enter_context(tarfile.open(fileobj=stream, mode="r|*", tarinfo=CheckedTarInfo))
                for entry in archive:
                    check_cancel()
                    if entry.isdir() and entry.name in {".", "./"}:
                        continue
                    relative = admit(entry.name, "directory" if entry.isdir() else "link" if entry.issym() or entry.islnk() else "file")
                    if entry.isdir():
                        staging.joinpath(*relative.parts).mkdir(parents=True, exist_ok=True)
                        continue
                    if entry.issym() or entry.islnk():
                        target = _link_destination(relative.as_posix(), entry.linkname, hardlink=entry.islnk())
                        safe_path(target)
                        links[relative.as_posix()] = {"target": target, "original": entry.linkname, "mode": entry.mode}
                    elif entry.isfile() and not entry.sparse:
                        source = archive.extractfile(entry)
                        if source is None:
                            raise RuntimeArchiveError("The runtime archive entry has no readable data.")
                        with source:
                            copy_file(relative, source, entry.size, entry.mode)
                    else:
                        raise RuntimeArchiveError("Runtime archives cannot contain devices, sparse files or other special entries.")
        # Resolve against archive records only; no filesystem link is ever created.
        for name, link in links.items():
            check_cancel()
            current, chain = link["target"], {name}
            for _ in range(64):
                if current in chain:
                    raise RuntimeArchiveError("Runtime archive file links contain a cycle.")
                chain.add(current)
                if current in by_name:
                    break
                if current not in links:
                    raise RuntimeArchiveError("Runtime archive file link has no in-package regular-file target.")
                current = links[current]["target"]
            else:
                raise RuntimeArchiveError("Runtime archive file link chain exceeds its inspection budget.")
            target = by_name[current]
            with staging.joinpath(*PurePosixPath(current).parts).open("rb") as source:
                copy_file(safe_path(name), source, target["bytes"], 0o700 if target["executable"] else 0o600,
                          link={"target": link["original"], "resolved": current})
    except decoding_errors as exc:
        raise RuntimeArchiveError("The runtime ZIP/TAR/TAR.GZ/TGZ/TAR.ZST archive could not be decoded within its integrity and resource limits.") from exc
    return records
