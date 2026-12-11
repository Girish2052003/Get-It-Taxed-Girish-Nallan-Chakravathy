"""A bounded local worker keeps slow ML out of the audit/desktop host."""
from __future__ import annotations

import atexit
import copy
from contextlib import contextmanager
import math
import multiprocessing as mp
import os
from pathlib import Path
import sys
import threading
import time
from .resources import resources, process_rss


class LearningInterrupted(RuntimeError):
    """Optional work stopped before its outcome could be accepted."""


class ColdAssetUnavailable(RuntimeError):
    """A measured cold model cannot fit this unchanged foreground budget."""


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
        self.resident_asset = None
        self.last_startup = {"status": "not_started"}
        self.dependency_paths = dependency_paths or (lambda: [])
        self.lock = threading.RLock()
        atexit.register(self.close)

    @staticmethod
    def _asset_key(adapter, config):
        asset = (config or {}).get("local_asset")
        if (not getattr(adapter, "needs_asset", False) or not isinstance(asset, dict)
                or not asset.get("sha256") or not asset.get("files") or not isinstance(asset.get("path"), str)):
            return None
        return adapter.spec.id, str(Path(asset["path"]).resolve()), asset["sha256"]

    def asset_readiness(self, adapter, config, *, timeout_ms=None):
        key = self._asset_key(adapter, config)
        if key is None:
            return {"state": "not_established", "warm": False, "observed_cold_ms": None}
        warm = (self.process is not None and self.process.is_alive() and self.resident_asset == key
                and self.runtime_roots == tuple((config or {}).get("_dependency_paths", [])))
        qualification = config["local_asset"].get("functional_evaluation", {})
        observations = qualification.get("request_elapsed_ms", [])
        observed = qualification.get("cold_start_ms", observations[0] if isinstance(observations, list) and observations else None)
        if type(observed) not in (int, float) or not math.isfinite(observed) or observed <= 0:
            observed = None
        budget = timeout_ms if timeout_ms is not None else config.get("max_runtime_ms", 1200)
        unavailable = not warm and observed is not None and observed > budget
        return {"state": "warm" if warm else "cold_budget_unavailable" if unavailable else "cold",
                "warm": warm, "observed_cold_ms": observed, "request_budget_ms": budget,
                "ordinary_request_eligible": warm or not unavailable,
                "preparation": "authorized_idle_qualification" if unavailable else None}

    def _start(self, dependency_paths=(), cancelled=None, timeout_ms=15000, *, deadline=None):
        if self.process is not None and self.process.is_alive() and self.runtime_roots == tuple(dependency_paths):
            return
        self.close()
        started = time.monotonic()
        effective_deadline = started + max(.1, timeout_ms / 1000)
        if deadline is not None:
            effective_deadline = min(effective_deadline, deadline)
        effective_budget_ms = max(0., (effective_deadline - started) * 1000)
        context = mp.get_context("spawn")
        received, sent = context.Pipe()
        process = context.Process(target=_worker, args=(sent, dependency_paths), name="GetItTaxed-local-learning", daemon=True)
        if time.monotonic() >= effective_deadline:
            received.close()
            sent.close()
            process.close()
            self.last_startup = {"status": "readiness_timeout", "elapsed_ms": (time.monotonic() - started) * 1000,
                                 "budget_ms": timeout_ms, "effective_budget_ms": effective_budget_ms,
                                 "alive": False, "exit_code": None}
            raise TimeoutError("The local learning worker could not start within the caller's time budget.")
        try:
            process.start()
        except Exception as exc:
            received.close()
            sent.close()
            self.last_startup = {"status": "launch_failed", "error_type": type(exc).__name__,
                                 "elapsed_ms": (time.monotonic() - started) * 1000, "budget_ms": timeout_ms,
                                 "effective_budget_ms": effective_budget_ms}
            raise RuntimeError("The local learning process could not start: " + type(exc).__name__) from exc
        sent.close()
        self.process, self.connection = process, received
        self.runtime_roots = tuple(dependency_paths)
        def finish(status):
            self.last_startup = {"status": status, "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
                                 "budget_ms": timeout_ms, "effective_budget_ms": effective_budget_ms,
                                 "alive": process.is_alive(), "exit_code": process.exitcode}
            return self.last_startup

        def eligible():
            if cancelled is not None and cancelled():
                finish("cancelled")
                self.close()
                raise LearningInterrupted("Optional learning was paused before the worker became ready.")
            remaining = effective_deadline - time.monotonic()
            if remaining <= 0:
                observation = finish("readiness_timeout")
                self.close()
                raise TimeoutError(f"The local learning worker exhausted its time budget before readiness within {effective_budget_ms:.3f} ms "
                                   f"(configured startup cap {timeout_ms} ms; observed {observation['elapsed_ms']} ms; "
                                   f"alive={observation['alive']}; exit code {observation['exit_code']}).")
            return remaining

        while True:
            ready = received.poll(min(.05, eligible()))
            eligible()
            if ready:
                break
            if not process.is_alive():
                observation = finish("exited_before_ready")
                self.close()
                raise RuntimeError(f"The local learning worker exited before readiness (exit code {observation['exit_code']}; {observation['elapsed_ms']} ms).")
        try:
            receipt = received.recv()
        except (EOFError, BrokenPipeError, OSError):
            observation = finish("readiness_channel_closed")
            self.close()
            raise RuntimeError(f"The local learning worker closed its readiness channel (exit code {observation['exit_code']}; {observation['elapsed_ms']} ms).") from None
        eligible()
        if receipt != {"ready": True}:
            finish("invalid_readiness_receipt")
            self.close()
            raise RuntimeError("The local learning worker sent an invalid startup receipt.")
        finish("ready")

    @contextmanager
    def _execution_lock(self, deadline):
        # An ordinary request cannot wait behind another operation and then
        # acquire a fresh budget. Direct training retains its existing lock and
        # separately bounded startup policy when no caller deadline is supplied.
        if deadline is None:
            with self.lock:
                yield
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not self.lock.acquire(timeout=remaining):
            raise TimeoutError("This algorithm reached the configured local time budget before execution.")
        try:
            yield
        finally:
            self.lock.release()

    def execute_current(self, adapter, action, payload, **kwargs):
        """Resolve current libraries for an untrained request, never model pins."""
        return self.execute(adapter, action, payload, resolve_current_dependencies=True, **kwargs)

    def execute(self, adapter, action, payload, *, state=None, config=None, timeout_ms=1200, cancelled=None,
                resolve_current_dependencies=False, deadline=None):
        if deadline is not None and (type(deadline) not in (int, float) or not math.isfinite(deadline)):
            raise ValueError("An execution deadline must be a finite monotonic time.")

        def caller_eligible():
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("This algorithm reached the configured local time budget before execution.")

        with self._execution_lock(deadline):
            caller_eligible()
            if cancelled is not None and cancelled():
                raise LearningInterrupted("Optional learning was paused before execution.")
            admitted = list(self.dependency_paths())
            if resolve_current_dependencies:
                # This Python call-site option is never read from caller/model
                # JSON. Tentative locations are not passed into the worker;
                # every root here has just passed the full admission checks.
                config = copy.deepcopy(config or {})
                config["_dependency_paths"] = list(admitted)
            roots = (config or {}).get("_dependency_paths", [])
            allowed = set(admitted)
            if not isinstance(roots, list) or any(not isinstance(root, str) or root not in allowed for root in roots):
                self.close()
                raise ValueError("A requested optional ML library is no longer admitted.")
            if self.runtime_roots is not None and any(root not in allowed for root in self.runtime_roots):
                # Current-root resolution can discard an invalid pack. Retire
                # its old process even if the new request then defers a cold
                # encoder before worker startup.
                self.close()
            caller_eligible()
            asset_key = self._asset_key(adapter, config)
            readiness = self.asset_readiness(adapter, config or {}, timeout_ms=timeout_ms) if asset_key else None
            if (readiness and readiness["state"] == "cold_budget_unavailable"
                    and (config or {}).get("_asset_qualification") != asset_key[2]):
                raise ColdAssetUnavailable(f"The qualified encoder is cold in this worker; its measured {readiness['observed_cold_ms']:.0f} ms "
                    f"initialization exceeds the unchanged {timeout_ms:.0f} ms request budget. Authorized idle qualification can warm it; this request uses a local fallback.")
            budget = resources(config or {})["worker_memory_budget_bytes"]
            if budget <= 0:
                raise MemoryError("The measured free memory is below the configured reserve.")
            caller_eligible()
            startup_options = {"deadline": deadline} if deadline is not None else {}
            self._start(roots, cancelled, (config or {}).get("worker_startup_timeout_ms", 15000), **startup_options)
            execution_deadline = time.monotonic() + max(.001, timeout_ms / 1000)
            if deadline is not None:
                execution_deadline = min(execution_deadline, deadline)

            def eligible():
                if cancelled is not None and cancelled():
                    self.close()
                    raise LearningInterrupted("Optional learning yielded to the user's work.")
                remaining = execution_deadline - time.monotonic()
                if remaining <= 0:
                    self.close()
                    raise TimeoutError("This algorithm reached the configured local time budget.")
                return remaining

            try:
                if asset_key and asset_key != self.resident_asset:
                    self.resident_asset = None
                eligible()
                self.connection.send((adapter, action, payload, state, config or {}))
                while True:
                    ready = self.connection.poll(min(.05, eligible()))
                    eligible()
                    rss = process_rss(self.process.pid)
                    if rss is not None and rss > budget:
                        self.close()
                        raise MemoryError("The local learning worker exceeded its configured memory budget.")
                    eligible()
                    if ready:
                        break
                reply = self.connection.recv()
                eligible()
            except TimeoutError:
                raise
            except (EOFError, BrokenPipeError, OSError):
                self.close()
                raise RuntimeError("The local learning worker stopped; the audit core is unchanged.") from None
            if not reply.get("ok"):
                raise ValueError(reply.get("error", "Local learning failed."))
            if asset_key and reply["result"].get("details", {}).get("model_cache_retained") is True:
                self.resident_asset = asset_key
            return reply["result"]

    def close(self):
        with self.lock:
            connection, process = self.connection, self.process
            self.connection = self.process = None
            self.runtime_roots = None
            self.resident_asset = None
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
