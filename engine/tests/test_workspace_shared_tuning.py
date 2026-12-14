"""Source-bound tests for separately reviewed, non-destructive shared tuning."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from getittaxed.service import Application
from getittaxed.intelligence.store import DEFAULTS, TUNING_CHOICES, INTEGER_TUNING_LIMITS
from getittaxed.intelligence.alia.policy import PolicyStore, DEFAULT_POLICY, RESOURCE_LIMITS


class SharedTuning(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = Application(Path(temporary.name) / "state")
        self.addCleanup(self.app.shutdown)
        self.policy = PolicyStore(self.app.data_dir)

    def call(self, method="workspace.settings", **params):
        return self.app.dispatch(method, {"mode": "deterministic", **params})

    def review(self, subsystem, values):
        return self.call("workspace.save", shared_settings={"subsystem": subsystem, "values": values}, preview=True)

    def apply(self, subsystem, values, preview):
        return self.call("workspace.save", shared_settings={"subsystem": subsystem, "values": values},
                         confirmation=preview["preview"]["token"])

    def test_complete_real_schema_without_identifiers_or_paths(self):
        result = self.call()
        sections = {s["id"]: s for s in result["shared_configuration"]}
        self.assertEqual(set(sections), {"aicl", "alia"})
        for name, keys, initial in (("aicl", TUNING_CHOICES, DEFAULTS),
                                    ("alia", RESOURCE_LIMITS, DEFAULT_POLICY)):
            fields = {f["key"]: f for f in sections[name]["fields"]}
            self.assertEqual(set(fields), set(keys))
            self.assertTrue(all(f["scope"] == "application" and f["factory"] == initial[k]
                                for k, f in fields.items()))
        encoded = json.dumps(sections)
        for word in ("organization_id", "user_id", "local_assets", "catalogue_sha256", "api_key"):
            self.assertNotIn(word, encoded)
        self.assertEqual(INTEGER_TUNING_LIMITS["max_runtime_ms"],
                         tuple(sections["aicl"]["fields"][next(i for i, f in enumerate(sections["aicl"]["fields"])
                               if f["key"] == "max_runtime_ms")][k] for k in ("min", "max")))

    def test_aicl_preview_commit_stale_rejection_and_reset(self):
        before = self.app.intelligence.config()
        values = {"max_algorithms": 6, "max_runtime_ms": 2400}
        preview = self.review("aicl", values)
        self.assertEqual(self.app.intelligence.config(), before)
        self.assertEqual({x["key"] for x in preview["preview"]["changes"]}, set(values))
        self.app.intelligence.store.configure({"max_items": 256})
        with self.assertRaises(ValueError):
            self.apply("aicl", values, preview)
        self.apply("aicl", values, self.review("aicl", values))
        after = self.app.intelligence.config()
        self.assertEqual({k: after[k] for k in values}, values)
        self.assertEqual(after["max_items"], 256)
        self.app.intelligence.store.configure({"behavior_enabled": False, "background_learning": False})
        review = self.call("workspace.reset", group="aicl_tuning", preview=True)
        self.call("workspace.reset", group="aicl_tuning", confirmation=review["preview"]["token"])
        restored = self.app.intelligence.config()
        self.assertEqual({k: restored[k] for k in TUNING_CHOICES}, {k: DEFAULTS[k] for k in TUNING_CHOICES})
        self.assertFalse(restored["behavior_enabled"])
        self.assertFalse(restored["background_learning"])

    def test_actual_algorithm_policy_registry_preview_and_reset(self):
        from getittaxed.forecast_models import MODELS, candidates
        from decimal import Decimal
        service = self.app.intelligence
        original = service.config()
        settings = self.call()
        field = next(f for f in settings["shared_configuration"][0]["fields"] if f["key"] == "disabled_algorithms")
        registered = {s["id"] for s in service.registry.specifications()}
        ids = {x["id"] for x in field["options"]}
        self.assertEqual(ids, registered | set(MODELS))
        self.assertEqual(field["factory"], [])
        for invalid in (["invented"], ["naive"], ["holt", "holt"], "holt"):
            with self.assertRaises(ValueError):
                self.review("aicl", {"disabled_algorithms": invalid})
        changes = {"disabled_algorithms": ["content_recommendation", "holt"]}
        preview = self.review("aicl", changes)
        self.assertEqual(service.config(), original)
        self.apply("aicl", changes, preview)
        config = service.config()
        self.assertEqual(config["disabled_algorithms"], changes["disabled_algorithms"])
        self.assertFalse(next(x for x in service.registry.catalogue(config) if x["id"] == "content_recommendation")["available"])
        active, skipped = candidates([Decimal(i) for i in range(60)], {**config, "learning_enabled": True, "ml_window": 256, "season_length": 12})
        self.assertIn("holt", skipped)
        self.assertNotIn("holt", active)
        self.assertEqual({k:v for k,v in config.items() if k != "disabled_algorithms"}, {k:v for k,v in original.items() if k != "disabled_algorithms"})
        reset = self.call("workspace.reset", group="aicl_tuning", preview=True)
        self.call("workspace.reset", group="aicl_tuning", confirmation=reset["preview"]["token"])
        self.assertEqual(service.config()["disabled_algorithms"], [])

    def test_alia_joint_limits_and_scope_preservation(self):
        before = self.policy.get()
        values = {"max_pack_bytes": 2 * 1024**3, "daily_download_bytes": 3 * 1024**3}
        with self.assertRaises(ValueError):
            self.review("alia", {"max_pack_bytes": values["max_pack_bytes"]})
        preview = self.review("alia", values)
        self.assertEqual(self.policy.get(), before)
        self.apply("alia", values, preview)
        changed = self.policy.get()
        self.assertEqual({k: changed[k] for k in values}, values)
        self.assertFalse(changed["autonomous_provisioning"])
        self.assertFalse(changed["onboarding_completed"])
        self.assertFalse(changed["persistent_runtime"])
        review = self.call("workspace.reset", group="alia_resources", preview=True)
        self.call("workspace.reset", group="alia_resources", confirmation=review["preview"]["token"])
        restored = self.policy.get()
        self.assertEqual({k: restored[k] for k in RESOURCE_LIMITS}, {k: DEFAULT_POLICY[k] for k in RESOURCE_LIMITS})
        self.assertEqual({k: restored[k] for k in before if k not in RESOURCE_LIMITS}, 
                         {k: before[k] for k in before if k not in RESOURCE_LIMITS})

    def test_reject_permission_changes_mixed_operations_invalid_ranges_and_cas(self):
        for subsystem, values in (("aicl", {"behavior_enabled": True}), ("aicl", {"user_id": "other"}),
                                  ("alia", {"persistent_runtime": True}), ("alia", {"max_pack_bytes": True}),
                                  ("aicl", {"max_runtime_ms": 1}), ("aicl", {"min_training_samples": 90000})):
            with self.subTest(subsystem=subsystem, values=values), self.assertRaises(ValueError):
                self.review(subsystem, values)
        with self.assertRaises(ValueError):
            self.call("workspace.save", preview=True, values={"theme": "dark"},
                      shared_settings={"subsystem": "aicl", "values": {"max_algorithms": 4}})
        with self.assertRaises(ValueError):
            self.apply("aicl", {"max_algorithms": 4}, {"preview": {"token": "invalid"}})
        previous = self.app.intelligence.config()
        self.app.intelligence.store.configure({"max_items": 256})
        with self.assertRaises(ValueError):
            self.app.intelligence.configure_reviewed_tuning({"max_algorithms": 4}, expected=previous)
        policy = self.policy.get()
        self.policy.configure_resources({"preparation_timeout_seconds": 50}, expected=policy)
        with self.assertRaises(ValueError):
            self.policy.configure_resources({"preparation_timeout_seconds": 60}, expected=policy)
        self.assertEqual(self.policy.get()["preparation_timeout_seconds"], 50)


if __name__ == "__main__":
    unittest.main()
