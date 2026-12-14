"""Iterative top-down traversal of a local source tree.

Directory and file admission remains the caller's responsibility. The mutable
directory list is deliberately compatible with top-down os.walk: caller pruning
and sorting determine the actual visit order. No directory iterator stays open
while the caller hashes or extracts a file.
"""
import errno
import os
import stat


def walk_topdown(root, *, onerror):
    pending = [os.fspath(root)]
    while pending:
        path = pending.pop()
        try:
            # Recheck at descent: a directory replaced with a link after the
            # parent was enumerated is not silently traversed.
            current = os.lstat(path)
            if (not stat.S_ISDIR(current.st_mode)
                    or getattr(current, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                raise OSError(errno.ENOTDIR, "Source directory changed or redirects traversal", path)
            directories, files = [], []
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        is_directory = entry.is_dir()
                    except OSError:
                        # Keep the name in the inventory so the caller's fresh
                        # stat reports the actual access failure.
                        is_directory = False
                    (directories if is_directory else files).append(entry.name)
        except OSError as exc:
            onerror(exc)
            continue
        yield path, directories, files
        pending.extend(os.path.join(path, name) for name in reversed(directories))
