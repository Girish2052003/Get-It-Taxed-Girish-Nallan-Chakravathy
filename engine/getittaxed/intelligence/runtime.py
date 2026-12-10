"""A bounded local worker keeps slow ML out of the audit/desktop host."""
from __future__ import annotations

import atexit
import multiprocessing as mp
import os
import sys
import threading
import time
from .resources import resources, process_rss


def _worker(connection, dependency_paths):
    # These are local-only adapters. A pretrained adapter must never download a
    # missing asset, run hub code, or use cloud telemetry behind the user's back.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    sys.dont_write_bytecode = True
    # These roots were admitted by the parent. Append them without executing
    # site/.pth startup hooks or replacing the application's own imports.
    sys.path.extend(path for path in dependency_paths if path not in sys.path)
    parent = mp.parent_process()
    def watch_parent():
        while parent is not None and parent.is_alive():
            time.sleep(.2)
        os._exit(0)
    if parent is not None:
        threading.Thread(target=watch_parent, daemon=True).start()
    with open(os.devnull, "w") as sink:
        sys.stdout, sys.stderr = sink, sink
        try:
            connection.send({"ready": True})
            while True:
                request = connection.recv()
                if request is None:
                    return
                try:
                    adapter, action, payload, state, config = request
                    if action == "fit":
                        output = adapter.fit(payload, config=config, previous=state)
                    elif action == "run":
                        output = adapter.run(payload, state=state, config=config)
                    else:
                        raise ValueError("Unknown local learning action.")
                    connection.send({"ok": True, "result": output})
                except Exception as exc:
                    connection.send({"ok": False, "error": type(exc).__name__ + ": " + str(exc)[:1000]})
        except (EOFError, BrokenPipeError, OSError):
            return
        finally:
            connection.close()


class LocalExecutor:
    def __init__(self, *, dependency_paths=None):
        self.process = None
        self.connection = None
        self.runtime_roots = None
        self.dependency_paths = dependency_paths or (lambda: [])
        self.lock = threading.RLock()
        atexit.register(self.close)

    def _start(self, dependency_paths=()):
        if self.process is not None and self.process.is_alive() and self.runtime_roots == tuple(dependency_paths):
            return
        self.close()
        context = mp.get_context("spawn")
        received, sent = context.Pipe()
        process = context.Process(target=_worker, args=(sent, dependency_paths), name="GetItTaxed-local-learning", daemon=True)
        process.start()
        sent.close()
        self.process, self.connection = process, received
        self.runtime_roots = tuple(dependency_paths)
        if not received.poll(5) or received.recv() != {"ready": True}:
            self.close()
            raise TimeoutError("The local learning worker did not become ready.")

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=1200):
        with self.lock:
            roots = (config or {}).get("_dependency_paths", [])
            allowed = set(self.dependency_paths())
            if not isinstance(roots, list) or any(not isinstance(root, str) or root not in allowed for root in roots):
                self.close()
                raise ValueError("A requested optional ML library is no longer admitted.")
            budget = resources(config or {})["worker_memory_budget_bytes"]
            if budget <= 0:
                raise MemoryError("The measured free memory is below the configured reserve.")
            self._start(roots)
            try:
                self.connection.send((adapter, action, payload, state, config or {}))
                deadline = time.monotonic() + max(.001, timeout_ms / 1000)
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        self.close()
                        raise TimeoutError("This algorithm reached the configured local time budget.")
                    ready = self.connection.poll(min(.05, remaining))
                    rss = process_rss(self.process.pid)
                    if rss is not None and rss > budget:
                        self.close()
                        raise MemoryError("The local learning worker exceeded its configured memory budget.")
                    if ready:
                        break
                reply = self.connection.recv()
            except TimeoutError:
                raise
            except (EOFError, BrokenPipeError, OSError):
                self.close()
                raise RuntimeError("The local learning worker stopped; the audit core is unchanged.") from None
            if not reply.get("ok"):
                raise ValueError(reply.get("error", "Local learning failed."))
            return reply["result"]

    def close(self):
        with self.lock:
            connection, process = self.connection, self.process
            self.connection = self.process = None
            self.runtime_roots = None
            if connection is not None:
                try:
                    connection.close()
                except OSError:
                    pass
            if process is not None:
                if process.is_alive():
                    process.terminate()
                process.join(timeout=.5)
                if process.is_alive():
                    process.kill()
                    process.join(timeout=.5)
                process.close()
