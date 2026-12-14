"""Cross-owner reset review and interruption checks on isolated application state."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed.service import Application
from getittaxed.workspace_settings import Profiles
from getittaxed.workspace_catalog import RUNTIME
from getittaxed.workspace_runtime import _limits
from getittaxed.intelligence.alia.policy import PolicyStore, DEFAULT_POLICY, RESOURCE_LIMITS
from getittaxed.intelligence.store import DEFAULTS, TUNING_CHOICES


class FactoryReset(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.app=Application(self.root/"state")
        self.addCleanup(self.app.shutdown)
        self.policy=PolicyStore(self.app.data_dir)
        self.app.dispatch("workspace.save",{"mode":"deterministic","values":{
            "theme":"dark","adaptation_level":"static","remember_history":True}})
        self.app.dispatch("workspace.save",{"mode":"hybrid","company":"A","values":{"font_size":30}})
        p=Profiles(self.app)
        p.history("deterministic",{},{"action":"analytics","prompt":"Synthetic question"})
        self.history=p.history_path("deterministic",{})
        self.history_bytes=self.history.read_bytes()
        self.app.store.save({**self.app.store.public_config(),"max_workers":7,"worker_selection":"manual",
                            "max_run_cost_usd":"10","max_usd_per_million_tokens":"20"})
        self.app.intelligence.store.configure({"max_algorithms":2,"disabled_algorithms":["holt"],
                                                "behavior_enabled":True})
        self.policy.configure_resources({"preparation_timeout_seconds":77},expected=self.policy.get())
        self.protected=self.root/"audit.xlsx"
        self.protected.write_bytes(b"untouched")

    def snapshot(self):
        p=Profiles(self.app)
        return p.data,p.config,p.learning,self.policy.get()

    def preview(self):
        return self.app.dispatch("workspace.reset",{"mode":"deterministic","group":"maximum_application","preview":True})

    def apply(self,view):
        return self.app.dispatch("workspace.reset",{"mode":"deterministic","group":"maximum_application",
                                  "confirmation":view["preview"]["token"]})

    def assert_restored(self):
        profile=Profiles(self.app)
        self.assertFalse(profile.data["profiles"])
        self.assertFalse(profile.data["companies"])
        self.assertEqual(profile.values("deterministic",{})[2]["adaptation_level"],"maximum")
        self.assertEqual({k:profile.config[k] for k in RUNTIME},_limits(None))
        self.assertEqual({k:profile.learning[k] for k in TUNING_CHOICES},{k:DEFAULTS[k] for k in TUNING_CHOICES})
        self.assertEqual({k:self.policy.get()[k] for k in RESOURCE_LIMITS},{k:DEFAULT_POLICY[k] for k in RESOURCE_LIMITS})
        self.assertTrue(profile.learning["behavior_enabled"])
        self.assertEqual(profile.config["max_run_cost_usd"],"10")
        self.assertEqual(profile.config["max_usd_per_million_tokens"],"20")
        self.assertEqual(self.history.read_bytes(),self.history_bytes)
        self.assertEqual(self.protected.read_bytes(),b"untouched")

    def test_exact_four_store_review_and_restore(self):
        before=self.snapshot()
        review=self.preview()
        self.assertEqual(before,self.snapshot())
        self.assertEqual({x["id"] for x in review["preview"]["steps"]},{"profiles","runtime","aicl","alia"})
        self.assertEqual({x["subsystem"] for x in review["preview"]["changes"]},{"profiles","runtime","aicl","alia"})
        result=self.apply(review)
        self.assertEqual(result["factory_reset"]["status"],"complete",result["factory_reset"])
        self.assertTrue(all(x["status"]=="complete" for x in result["factory_reset"]["steps"]))
        self.assert_restored()
        self.assertEqual(self.preview()["preview"]["changes"],[])

    def test_stale_review_and_interrupted_store_require_fresh_review(self):
        old=self.preview()
        self.app.intelligence.store.configure({"max_algorithms":3})
        before=self.snapshot()
        with self.assertRaises(ValueError):
            self.apply(old)
        self.assertEqual(before,self.snapshot())
        review=self.preview()
        with patch.object(PolicyStore,"configure_resources",side_effect=OSError("synthetic write failure")):
            result=self.apply(review)
        journal=result["factory_reset"]
        self.assertEqual(journal["status"],"incomplete",journal)
        self.assertEqual([x["status"] for x in journal["steps"]],["complete","complete","complete","needs_review"])
        self.assertEqual(self.policy.get()["preparation_timeout_seconds"],77)
        self.assertEqual(self.app.dispatch("workspace.settings",{})["factory_reset_progress"],journal)
        with self.assertRaises(ValueError):
            self.apply(review)
        remaining=self.preview()
        self.assertEqual({x["subsystem"] for x in remaining["preview"]["changes"]},{"alia"})
        completed=self.apply(remaining)
        self.assertEqual(completed["factory_reset"]["status"],"complete")
        self.assert_restored()
