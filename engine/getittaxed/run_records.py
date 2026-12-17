"""Read the atomically replaced audit record from every execution layer."""

import errno
import json
import os
import time


def read_run_record(path, *, seconds=1.0, loader=None):
    """Open one complete checkpoint through bounded Windows sharing conflicts.

    A finished branch can publish run.json while the next branch loads
    its retained guidance, even with one worker. Spawned workers and the
    supervisor also have separate locks. Retry only the checkpoint read,
    never a financial task or a write. A stricter loader (audit memory)
    rechecks its path, size and JSON policy on every attempted read.
    """
    deadline = time.monotonic() + seconds
    delay = .01
    while True:
        try:
            if loader is not None:
                return loader(path)
            text = path.read_text(encoding="utf-8")
        except PermissionError as error:
            code = getattr(error, "winerror", None)
            # CRT file reads can expose only EACCES for a sharing conflict.
            # Explicit access denial (WinError 5) and POSIX errors still fail
            # immediately; persistent ambiguous EACCES keeps its original error.
            sharing = os.name == "nt" and (code in {32, 33} or (code is None and error.errno == errno.EACCES))
            remaining = deadline - time.monotonic()
            if not sharing or remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(.1, delay * 2)
        else:
            # Parsing is outside the retry: corrupt checkpoints are never hidden.
            return json.loads(text)
