"""A bounded local worker keeps slow ML out of the audit/desktop host."""
from __future__ import annotations

import atexit
import multiprocessing as mp
import os
import sys
import threading
import time
from .resources import resources, process_rss


class LearningInterrupted(RuntimeError):
    """Optional work stopped before its outcome could be accepted."""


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
        self.last_startup = {"status": "not_started"}
        self.dependency_paths = dependency_paths or (lambda: [])
        self.lock = threading.RLock()
        atexit.register(self.close)

    def _start(self, dependency_paths=(), cancelled=None, timeout_ms=15000):
        if self.process is not None and self.process.is_alive() and self.runtime_roots == tuple(dependency_paths):
            return
        self.close()
        started = time.monotonic()
        context = mp.get_context("spawn")
        received, sent = context.Pipe()
        process = context.Process(target=_worker, args=(sent, dependency_paths), name="GetItTaxed-local-learning", daemon=True)
        try:
            process.start()
        except Exception as exc:
            received.close()
            sent.close()
            self.last_startup = {"status": "launch_failed", "error_type": type(exc).__name__,
                                 "elapsed_ms": (time.monotonic() - started) * 1000, "budget_ms": timeout_ms}
            raise RuntimeError("The local learning process could not start: " + type(exc).__name__) from exc
        sent.close()
        self.process, self.connection = process, received
        self.runtime_roots = tuple(dependency_paths)
        deadline = started + max(.1, timeout_ms / 1000)
        def finish(status):
            self.last_startup = {"status": status, "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                 "budget_ms": timeout_ms, "alive": process.is_alive(), "exit_code": process.exitcode}
            return self.last_startup
        while not received.poll(.05):
            if cancelled is not None and cancelled():
                finish("cancelled")
                self.close()
                raise LearningInterrupted("Optional learning was paused before the worker became ready.")
            if not process.is_alive():
                observation = finish("exited_before_ready")
                self.close()
                raise RuntimeError(f"The local learning worker exited before readiness (exit code {observation['exit_code']}; {observation['elapsed_ms']} ms).")
            if time.monotonic() >= deadline:
                observation = finish("readiness_timeout")
                self.close()
                raise TimeoutError(f"The local learning worker did not become ready within {timeout_ms} ms "
                                   f"(observed {observation['elapsed_ms']} ms; alive={observation['alive']}; exit code {observation['exit_code']}).")
        try:
            receipt = received.recv()
        except (EOFError, BrokenPipeError, OSError):
            observation = finish("readiness_channel_closed")
            self.close()
            raise RuntimeError(f"The local learning worker closed its readiness channel (exit code {observation['exit_code']}; {observation['elapsed_ms']} ms).") from None
        if receipt != {"ready": True}:
            finish("invalid_readiness_receipt")
            self.close()
            raise RuntimeError("The local learning worker sent an invalid startup receipt.")
        finish("ready")

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=1200, cancelled=None):
        with self.lock:
            if cancelled is not None and cancelled():
                raise LearningInterrupted("Optional learning was paused before execution.")
            roots = (config or {}).get("_dependency_paths", [])
            allowed = set(self.dependency_paths())
            if not isinstance(roots, list) or any(not isinstance(root, str) or root not in allowed for root in roots):
                self.close()
                raise ValueError("A requested optional ML library is no longer admitted.")
            budget = resources(config or {})["worker_memory_budget_bytes"]
            if budget <= 0:
                raise MemoryError("The measured free memory is below the configured reserve.")
            self._start(roots, cancelled, (config or {}).get("worker_startup_timeout_ms", 15000))
            try:
                self.connection.send((adapter, action, payload, state, config or {}))
                deadline = time.monotonic() + max(.001, timeout_ms / 1000)
                while True:
                    if cancelled is not None and cancelled():
                        self.close()
                        raise LearningInterrupted("Optional learning yielded to the user's work.")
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
