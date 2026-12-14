"""Different presentations can share one clock tick, a replay cannot teach twice."""
import tempfile
import time
import unittest
from unittest.mock import patch

from getittaxed.intelligence import IntelligenceService, orchestrator


class RecommendationReceipts(unittest.TestCase):
    def test_simultaneous_choices_survive_same_clock_tick_and_replay_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            service = IntelligenceService(directory)
            actions = [{"id": "review", "label": "Review choices"}, {"id": "train", "label": "Train models"}]
            try:
                allowed = {"bm25", "content_recommendation"}
                disabled = [r["id"] for r in service.algorithms()["algorithms"] if r["id"] not in allowed]
                service.configure({"auto_learn": True, "selection_mode": "single", "exploration": 0.,
                                   "latency_weight": 0., "disabled_algorithms": disabled})
                scope = service.store.scope("client")["key"]
                # Equal measured durations can collide in receipt identities.
                # Keep the orchestrator and worker on the same live clock.
                with patch.object(orchestrator, "_recorded_duration_ms", return_value=0.):
                    budget = service.config()["max_runtime_ms"] / 1000
                    started = time.monotonic()
                    shown = []
                    for _ in range(8):
                        report = service.recommendations("client", actions)
                        self.assertEqual(report["duration_ms"], 0.)
                        self.assertTrue(all(row["duration_ms"] == 0. for row in report["results"]))
                        shown.append(report["decision_id"])
                        service.preference("client", report["decision_id"], "train")
                    # Simulate a user pausing between choices. A later request
                    # must have its own budget even if the earlier one expired.
                    time.sleep(budget)
                    self.assertGreater(time.monotonic() - started, budget)
                    result = service.recommendations("client", actions)
                self.assertEqual(result["duration_ms"], 0.)
                self.assertEqual([row["duration_ms"] for row in result["results"]], [0.])
                for identity in [*shown, result["decision_id"]]:
                    self.assertEqual(service.store.event(scope, identity)["duration_ms"], 0.)
                self.assertEqual(len(set(shown)), 8)
                self.assertNotIn(result["decision_id"], shown)
                self.assertTrue(result["learned"])
                self.assertEqual(result["ranking"][0], "train")
                champion, = service.store.champions(scope, "personalization")
                self.assertEqual(result["model_versions"], {"content_recommendation": champion["id"]})
                groups = {s["id"]: s["group"] for s in service.store.samples(scope, "personalization")}
                training = {groups[i] for i in champion["training_ids"]}
                holdout = {groups[i] for i in champion["holdout_ids"]}
                self.assertTrue(training and holdout and training.isdisjoint(holdout))
                self.assertEqual(result["actions_performed"], 0)
                self.assertEqual(len({s["group"] for s in service.store.samples(scope, "personalization")}), 8)
                self.assertEqual(service.store.counts(scope)["feedback"], 16)
                service.preference("client", shown[0], "train")
                self.assertEqual(service.store.counts(scope)["feedback"], 16)
            finally:
                service.close()
            reopened = IntelligenceService(directory)
            try:
                reopened.preference("client", shown[0], "train")
                self.assertEqual(reopened.store.counts(scope)["feedback"], 16)
            finally:
                reopened.close()
