"""Late optional predictions must never become eligible advice.

Controlled clocks exercise admission, IPC, validation and persistence boundaries
without sleeping or depending on the speed of a particular machine.
"""
from __future__ import annotations

import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from getittaxed.intelligence import IntelligenceService
from getittaxed.intelligence import orchestrator, runtime
from getittaxed.intelligence.contracts import Algorithm, AlgorithmSpec
from getittaxed.intelligence.registry import AlgorithmRegistry


class Clock:
    def __init__(self):
        self.value = 100.

    def monotonic(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class Process:
    pid = 123
    exitcode = None

    def __init__(self, alive=True):
        self.alive, self.closed, self.terminated = alive, False, False

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.alive, self.terminated, self.exitcode = False, True, 0

    def join(self, timeout=None):
        pass

    def kill(self):
        self.terminate()

    def close(self):
        self.closed = True


class Connection:
    def __init__(self, clock, *, poll=0., send=0., receive=0., replies=None):
        self.clock = clock
        self.poll_delay, self.send_delay, self.receive_delay = poll, send, receive
        self.replies = list(replies or [{"ok": True, "result": {
            "scores": [1.], "status": "ok", "details": {"model_cache_retained": True}}}])
        self.closed, self.sent, self.received = False, [], 0

    def poll(self, timeout):
        delay = self.poll_delay.pop(0) if isinstance(self.poll_delay, list) else self.poll_delay
        self.clock.advance(delay)
        return True

    def send(self, value):
        self.sent.append(value)
        self.clock.advance(self.send_delay)

    def recv(self):
        self.received += 1
        self.clock.advance(self.receive_delay)
        return copy.deepcopy(self.replies.pop(0))

    def close(self):
        self.closed = True


class WorkerDeadlineTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.adapter = SimpleNamespace(spec=SimpleNamespace(id="sentence_transformer"), needs_asset=True)
        self.config = {"_dependency_paths": [], "local_asset": {
            "path": str(Path(temporary.name)), "sha256": "a" * 64,
            "files": {"model.safetensors": "b" * 64}}}
        self.executor = runtime.LocalExecutor()
        self.addCleanup(self.executor.close)
        self.process, self.connection = Process(), Connection(self.clock)
        self.executor.process, self.executor.connection = self.process, self.connection
        self.executor.runtime_roots = ()
        self.enterContext(patch.object(runtime, "time", self.clock))
        self.enterContext(patch.object(runtime, "resources", return_value={"worker_memory_budget_bytes": 1024**2}))
        self.rss_delay = 0.
        def rss(_pid):
            self.clock.advance(self.rss_delay)
            return 1024
        self.enterContext(patch.object(runtime, "process_rss", side_effect=rss))

    def assert_rejected_and_reaped(self):
        with self.assertRaisesRegex(TimeoutError, "time budget"):
            self.executor.execute(self.adapter, "run", {"items": []}, config=self.config, timeout_ms=1200)
        self.assertTrue(self.process.terminated)
        self.assertTrue(self.process.closed)
        self.assertTrue(self.connection.closed)
        self.assertIsNone(self.executor.process)
        self.assertIsNone(self.executor.resident_asset)

    def test_ready_poll_after_deadline_is_rejected(self):
        self.connection.poll_delay = 1.201
        self.assert_rejected_and_reaped()
        self.assertEqual(self.connection.received, 0)

    def test_rss_measurement_cannot_admit_a_late_reply(self):
        self.connection.poll_delay, self.rss_delay = 1.19, .02
        self.assert_rejected_and_reaped()
        self.assertEqual(self.connection.received, 0)

    def test_deserialization_cannot_admit_a_late_result(self):
        self.connection.poll_delay, self.connection.receive_delay = 1.19, .02
        self.assert_rejected_and_reaped()
        self.assertEqual(self.connection.received, 1)

    def test_request_send_consumes_the_execution_budget(self):
        self.connection.send_delay = 1.201
        self.assert_rejected_and_reaped()

    def test_reply_at_the_exact_deadline_is_rejected(self):
        self.connection.poll_delay = 1.2
        self.assert_rejected_and_reaped()

    def test_timely_reply_keeps_the_verified_worker_and_residency(self):
        self.connection.poll_delay, self.rss_delay, self.connection.receive_delay = .1, .1, .1
        result = self.executor.execute(self.adapter, "run", {"items": []}, config=self.config, timeout_ms=1200)
        self.assertEqual(result["scores"], [1.])
        self.assertEqual(self.executor.resident_asset, self.executor._asset_key(self.adapter, self.config))
        self.assertFalse(self.process.closed)
        self.assertFalse(self.connection.closed)

    def test_cancellation_after_ready_poll_rejects_output(self):
        self.connection.poll_delay = .2
        with self.assertRaises(runtime.LearningInterrupted):
            self.executor.execute(self.adapter, "run", {"items": []}, config=self.config,
                                  cancelled=lambda: self.clock.value >= 100.1)
        self.assertTrue(self.process.closed)
        self.assertIsNone(self.executor.resident_asset)

    def test_current_library_admission_spends_the_callers_existing_deadline(self):
        def admitted():
            self.clock.advance(.7)
            return []
        self.executor.dependency_paths = admitted
        self.connection.poll_delay = .6
        with self.assertRaisesRegex(TimeoutError, "time budget"):
            self.executor.execute_current(self.adapter, "run", {"items": []},
                config=self.config, timeout_ms=1200, deadline=101.2)
        self.assertTrue(self.process.closed)
        self.assertEqual(self.connection.received, 0)
        self.assertIsNone(self.executor.resident_asset)

    def test_expired_admission_still_retires_a_removed_runtime_without_dispatch(self):
        def admitted():
            self.clock.advance(1.3)
            return []
        self.executor.dependency_paths = admitted
        self.executor.runtime_roots = ("removed-library-pack",)
        with self.assertRaisesRegex(TimeoutError, "time budget"):
            self.executor.execute_current(self.adapter, "run", {"items": []},
                config=self.config, timeout_ms=1200, deadline=101.2)
        self.assertTrue(self.process.closed)
        self.assertEqual(self.connection.sent, [])
        self.assertIsNone(self.executor.runtime_roots)

    def test_waiting_for_worker_ownership_cannot_reset_the_caller_budget(self):
        original_lock = self.executor.lock
        lock = Mock()
        lock.acquire.return_value = False
        self.executor.lock = lock
        try:
            with self.assertRaisesRegex(TimeoutError, "time budget"):
                self.executor.execute(self.adapter, "run", {}, config=self.config, deadline=100.2)
            self.assertAlmostEqual(lock.acquire.call_args.kwargs["timeout"], .2)
            lock.release.assert_not_called()
            self.assertEqual(self.connection.sent, [])
            self.assertFalse(self.process.closed)
        finally:
            self.executor.lock = original_lock

    def cold_worker(self, connection):
        self.executor.close()
        process, sent = Process(alive=False), Connection(self.clock)
        context = Mock()
        context.Pipe.return_value = connection, sent
        context.Process.return_value = process
        self.enterContext(patch.object(runtime.mp, "get_context", return_value=context))
        return process

    def test_late_startup_ready_receipt_is_rejected(self):
        received = Connection(self.clock, poll=.101, replies=[{"ready": True}])
        process = self.cold_worker(received)
        with self.assertRaises(TimeoutError):
            self.executor._start(timeout_ms=100)
        self.assertEqual(self.executor.last_startup["budget_ms"], 100)
        self.assertEqual(self.executor.last_startup["status"], "readiness_timeout")
        self.assertTrue(process.closed)
        self.assertIsNone(self.executor.process)

    def test_startup_ready_deserialization_cannot_exceed_its_cap(self):
        received = Connection(self.clock, poll=.09, receive=.02, replies=[{"ready": True}])
        process = self.cold_worker(received)
        with self.assertRaises(TimeoutError):
            self.executor._start(timeout_ms=100)
        self.assertEqual(self.executor.last_startup["status"], "readiness_timeout")
        self.assertTrue(process.closed)

    def test_smaller_caller_deadline_caps_startup_without_replacing_saved_policy(self):
        received = Connection(self.clock, poll=.051, replies=[{"ready": True}])
        process = self.cold_worker(received)
        with self.assertRaises(TimeoutError):
            self.executor._start(timeout_ms=500, deadline=100.05)
        self.assertEqual(self.executor.last_startup["budget_ms"], 500)
        self.assertAlmostEqual(self.executor.last_startup["effective_budget_ms"], 50.)
        self.assertTrue(process.closed)

    def test_startup_keeps_its_separate_explicit_cap_without_an_outer_deadline(self):
        received = Connection(self.clock, poll=[.2, .01], replies=[
            {"ready": True}, {"ok": True, "result": {"scores": [1.], "status": "ok"}}])
        self.cold_worker(received)
        result = self.executor.execute(self.adapter, "run", {"items": []},
            config={**self.config, "worker_startup_timeout_ms": 500}, timeout_ms=20)
        self.assertEqual(result["scores"], [1.])
        self.assertEqual(self.executor.last_startup["budget_ms"], 500)
        self.assertAlmostEqual(self.executor.last_startup["effective_budget_ms"], 500.)
        self.assertGreater(self.clock.value - 100., .2)


class FastAlgorithm(Algorithm):
    def __init__(self, identity="deadline_first"):
        self.spec = AlgorithmSpec(identity, "retrieval", ("retrieval_ranking",), complexity=0.)

    def run(self, payload, *, state=None, config=None):
        return {"scores": [1.], "status": "ok"}


class Executor:
    def __init__(self, clock):
        self.clock, self.calls = clock, []
        self.delays, self.errors = {}, {}
        self.output = {"scores": [1.], "status": "ok"}

    def execute(self, adapter, action, payload, **kwargs):
        self.calls.append({"algorithm": adapter.spec.id, **kwargs})
        self.clock.advance(self.delays.get(adapter.spec.id, 0.))
        if adapter.spec.id in self.errors:
            raise self.errors[adapter.spec.id]
        return copy.deepcopy(self.output)

    execute_current = execute

    def close(self):
        pass


class OrchestratorDeadlineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.clock, self.events = Clock(), []
        self.executor = Executor(self.clock)
        self.registry = AlgorithmRegistry([FastAlgorithm()])
        self.service = IntelligenceService(temporary.name, event=self.events.append,
                                           registry=self.registry, executor=self.executor)
        self.addCleanup(self.service.close)
        self.service.store.configure({"enabled": True, "auto_learn": False,
            "selection_mode": "single", "max_runtime_ms": 1200, "resource_adaptation": False})
        self.enterContext(patch.object(orchestrator, "time", self.clock))
        self.enterContext(patch.object(orchestrator, "resources", return_value={
            "available_cores": None, "available_bytes": None, "automatic": False}))

    def request(self):
        return self.service.request("retrieval_ranking", {"items": [{"id": "one", "text": "synthetic"}]})

    def assert_no_prediction(self, result):
        self.assertEqual(result["status"], "fallback", result)
        for field in ("algorithms", "results", "scores", "ranking"):
            self.assertEqual(result[field], [], result)
        self.assertEqual(result["model_versions"], {})
        self.assertIsNone(result["decision_id"])
        self.assertFalse(any(row.get("event") == "intelligence.decision" for row in self.events))

    def delay_parameters(self, seconds):
        original = self.registry.execution_parameters
        def parameters(*args, **kwargs):
            result = original(*args, **kwargs)
            self.clock.advance(seconds)
            return result
        self.enterContext(patch.object(self.registry, "execution_parameters", side_effect=parameters))

    def test_parameter_preparation_cannot_grant_a_stale_budget(self):
        self.delay_parameters(.4)
        result = self.request()
        self.assertEqual(result["status"], "executed", result)
        self.assertEqual(len(self.executor.calls), 1)
        self.assertLessEqual(self.executor.calls[0]["timeout_ms"], 800.001)
        self.assertAlmostEqual(self.executor.calls[0]["deadline"], 101.2)

    def test_expired_parameters_do_not_dispatch_an_algorithm(self):
        self.delay_parameters(1.3)
        self.assert_no_prediction(self.request())
        self.assertEqual(self.executor.calls, [])

    def test_selection_cost_is_inside_the_request_deadline(self):
        original = self.registry.catalogue
        def catalogue(*args, **kwargs):
            result = original(*args, **kwargs)
            self.clock.advance(1.3)
            return result
        with patch.object(self.registry, "catalogue", side_effect=catalogue):
            self.assert_no_prediction(self.request())
        self.assertEqual(self.executor.calls, [])

    def test_output_validation_expiry_never_persists_an_accepted_prediction(self):
        original = orchestrator.clean
        self.executor.output["validation_fixture"] = True
        def clean(value, **kwargs):
            result = original(value, **kwargs)
            if isinstance(value, dict) and value.get("validation_fixture"):
                self.clock.advance(1.3)
            return result
        with patch.object(orchestrator, "clean", side_effect=clean):
            self.assert_no_prediction(self.request())
        records = self.service.store.events(self.service.store.scope()["key"], kind="decision")
        self.assertTrue(all(row["status"] != "executed" and not row["algorithm_ids"] for row in records))

    def test_receipt_persistence_expiry_suppresses_delivery_without_rewriting_history(self):
        original = self.service.store.add_event
        def persist(*args, **kwargs):
            result = original(*args, **kwargs)
            self.clock.advance(1.3)
            return result
        with patch.object(self.service.store, "add_event", side_effect=persist):
            self.assert_no_prediction(self.request())
        records = self.service.store.events(self.service.store.scope()["key"], kind="decision")
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["status"], "executed")
        self.assertEqual(records[0]["algorithm_ids"], ["deadline_first"])

    def test_slow_performance_recording_cannot_accept_or_double_count_a_prediction(self):
        original = self.service.store.observe_performance
        def observe(*args, **kwargs):
            result = original(*args, **kwargs)
            self.clock.advance(1.3)
            return result
        with patch.object(self.service.store, "observe_performance", side_effect=observe) as recorded:
            self.assert_no_prediction(self.request())
        self.assertEqual(recorded.call_count, 1)
        records = self.service.store.events(self.service.store.scope()["key"], kind="decision")
        self.assertTrue(all(row["status"] != "executed" and not row["algorithm_ids"] for row in records))

    def test_expired_second_candidate_cannot_deliver_the_earlier_partial_prediction(self):
        self.registry.register(FastAlgorithm("deadline_second"))
        self.registry.register(FastAlgorithm("deadline_third"))
        self.service.store.configure({"selection_mode": "ensemble", "max_algorithms": 3})
        self.executor.delays = {"deadline_first": .8, "deadline_second": .2}
        self.executor.errors = {"deadline_second": TimeoutError("Synthetic execution deadline")}
        original = self.registry.execution_parameters
        def parameters(identity, *args, **kwargs):
            result = original(identity, *args, **kwargs)
            if identity == "deadline_second":
                self.clock.advance(.3)
            return result
        with patch.object(self.registry, "execution_parameters", side_effect=parameters):
            self.assert_no_prediction(self.request())
        self.assertEqual([row["algorithm"] for row in self.executor.calls], ["deadline_first", "deadline_second"])
        self.assertLessEqual(self.executor.calls[1]["timeout_ms"], 100.001)


if __name__ == "__main__":
    unittest.main()
