"""Different presentations can share one clock tick, a replay cannot teach twice."""
import tempfile
import time
import unittest
from types import SimpleNamespace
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
                tick = time.monotonic()
                # Only presentation timing is held constant. Real worker clocks,
                # evaluation, training admission and persistence are unchanged.
                with patch.object(orchestrator, "time", SimpleNamespace(monotonic=lambda: tick)):
                    shown = []
                    for _ in range(8):
                        report = service.recommendations("client", actions)
                        shown.append(report["decision_id"])
                        service.preference("client", report["decision_id"], "train")
                    result = service.recommendations("client", actions)
                self.assertEqual(len(set(shown)), 8)
                self.assertNotIn(result["decision_id"], shown)
                self.assertTrue(result["learned"])
                self.assertEqual(result["ranking"][0], "train")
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
