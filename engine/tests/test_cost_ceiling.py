"""Offline cost-policy checks across configuration, routing and attempted requests."""

import copy
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import localcontext
from pathlib import Path
from unittest.mock import patch

from getittaxed.config import (DEFAULTS, ConfigurationError, SettingsStore,
                               cost_budget_receipt, effective_token_limit)
from getittaxed.demo import create_demo
from getittaxed.providers import ProviderBudgetExhausted, ProviderError, ProviderGateway, ProviderUnavailable
from getittaxed.runtime_configuration import require_same_limits, validate_history
from getittaxed.service import Application
from getittaxed.shared_budget import SharedBudget
from getittaxed.workers import _AttemptBudget
from getittaxed.workspace_settings import Profiles


def policy(cost="0.000015", rate="2.5"):
    return {"max_run_cost_usd": cost, "max_usd_per_million_tokens": rate}


def routed():
    profile = {"id": "test", "protocol": "openai_chat", "model": "synthetic",
               "base_url": "http://127.0.0.1:11111/v1", "max_output_tokens": 256}
    return {**copy.deepcopy(DEFAULTS), "profiles": [profile],
            "roles": dict.fromkeys(("planner", "verifier", "repair"), "test")}


class CostCeilingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "model-budget.sqlite"

    def test_exact_floor_even_near_an_integer_and_under_reduced_precision(self):
        with localcontext() as precision:
            precision.prec = 3
            self.assertEqual(effective_token_limit({}), DEFAULTS["max_tokens_per_run"])
            self.assertEqual(effective_token_limit(policy()), 6)
            self.assertEqual(effective_token_limit(policy("0.000014" + "9" * 50)), 5)
            self.assertEqual(effective_token_limit(policy("000.001", "0.3")), 3333)
            self.assertEqual(effective_token_limit({**policy(), "max_tokens_per_run": 2}), 2)
            self.assertEqual(cost_budget_receipt(policy("0.001", "0.3"), 3333)["reserved_cost_usd"], "0.0009999")
            self.assertEqual(cost_budget_receipt({}, 33), {})
            self.assertEqual(effective_token_limit(policy("9" * 64, "0." + "0" * 61 + "1")), 1000000)

    def test_strict_pair_survives_reload_unrelated_save_and_rejected_changes(self):
        store = SettingsStore(self.root)
        store.save(policy())
        first = store.path.read_bytes()
        for bad in (None, True, 1, 0.5, "", " ", "0.1 ", "+1", "-0", "1e2", ".1", "1.", "12\n",
                    "٣", "１.0", "1,23", "NaN", "inf", "0" * 65, "1_2", [], {}):
            for invalid in (policy(bad), policy(rate=bad)):
                with self.subTest(invalid=invalid), self.assertRaises(ConfigurationError):
                    store.save(invalid)
        for incomplete in ({"max_run_cost_usd": ""}, {"max_usd_per_million_tokens": ""}, policy(rate="00.000")):
            with self.assertRaises(ConfigurationError):
                store.save(incomplete)
        self.assertEqual(store.path.read_bytes(), first)
        store.save({"max_workers": 2})
        self.assertEqual(effective_token_limit(SettingsStore(self.root).get()), 6)
        store.save(policy("", ""))
        self.assertEqual(effective_token_limit(store.get()), 1000000)

    def test_zero_disables_requests_and_old_unpriced_settings_remain_compatible(self):
        for index, value in enumerate(("0", "0.0000001")):
            budget = SharedBudget.for_run(self.root / f"{index}.sqlite", policy(value))
            for prompt in ("", "hello"):
                with self.assertRaises(ProviderBudgetExhausted):
                    budget.reserve(prompt, 0)
            self.assertEqual(budget.snapshot()["calls"], 0)
            self.assertEqual(budget.snapshot()["reserved_cost_usd"], "0")
        require_same_limits({}, policy("", ""))
        old = SharedBudget(self.path)
        old.reserve("abc", 2)
        self.assertEqual(old.snapshot(), SharedBudget.for_run(self.path, DEFAULTS).snapshot())
        self.assertNotIn("reserved_cost_usd", old.snapshot())

    def test_worker_retries_and_changed_model_share_attempted_transport_charge(self):
        settings = {**routed(), **policy("1", "10")}
        task = {"sheet": "Summary", "target": "B2"}
        context = {"scope": {}, "attempt_number": 1, "settings": settings, "run_dir": str(self.root)}
        worker = _AttemptBudget(context, task)
        gateway = ProviderGateway(settings, budget=worker)
        with patch.object(gateway, "_http", side_effect=ProviderUnavailable("interrupted")) as transport:
            with self.assertRaisesRegex(ProviderUnavailable, "interrupted"):
                gateway.request_json("repair", "role", "details", {"type": "object"})
            transport.assert_called_once()
        persisted = SharedBudget.for_run(self.path, settings)
        self.assertEqual(persisted.snapshot()["calls"], 1)
        self.assertGreater(persisted.snapshot()["reserved_tokens"], 256)
        remaining = persisted.max_tokens - persisted.snapshot()["reserved_tokens"]
        switched = copy.deepcopy(settings)
        switched["profiles"][0]["model"] = "replacement"
        require_same_limits(settings, switched)
        retry = _AttemptBudget({**context, "settings": switched, "attempt_number": 2}, task)
        retry.reserve("é", remaining - 2)
        with self.assertRaises(ProviderBudgetExhausted):
            worker.reserve("x", 0)
        self.assertEqual(worker.charged, 1)
        self.assertEqual(persisted.snapshot()["calls"], 2)
        self.assertEqual(persisted.snapshot()["reserved_tokens"], 100000)
        self.assertEqual(persisted.snapshot()["reserved_cost_usd"], "1")
        for changed in (policy("2", "20"), policy("", ""), {**policy("1", "10"), "max_tokens_per_run": 100000}):
            with self.assertRaises(ValueError):
                require_same_limits(settings, {**settings, **changed})
            with self.assertRaises(ProviderError):
                SharedBudget.for_run(self.path, {**settings, **changed})

    def test_atomic_cross_worker_reservations_cannot_overspend(self):
        def spend(_):
            budget = SharedBudget.for_run(self.path, policy())
            try:
                budget.reserve("a", 1)
                return True
            except ProviderBudgetExhausted:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(spend, range(16))), 3)
        receipt = SharedBudget.for_run(self.path, policy()).snapshot()
        self.assertEqual(receipt["calls"], 3)
        self.assertEqual(receipt["reserved_cost_usd"], "0.000015")

    def test_workspace_runtime_reset_undo_and_mode_overrides_retain_the_ceiling(self):
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        app.store.save({**policy(), "max_tokens_per_run": 123})
        app.dispatch("workspace.save", {"mode": "agentic", "values": {"max_tokens_per_run": 50000}})
        app.dispatch("workspace.save", {"mode": "hybrid", "values": {"max_tokens_per_run": 4}})
        for operation, raw_limit in (("runtime", DEFAULTS["max_tokens_per_run"]), ("runtime_undo", 123)):
            params = {"mode": "deterministic", "group": operation}
            preview = app.dispatch("workspace.reset", {**params, "preview": True})["preview"]
            app.dispatch("workspace.reset", {**params, "confirmation": preview["token"]})
            self.assertEqual(app.store.get()["max_tokens_per_run"], raw_limit)
            for mode, expected in (("agentic", 6), ("hybrid", 4), ("deterministic", 6)):
                settings = Profiles(app).execution(mode, {})
                self.assertEqual({key: settings[key] for key in policy()}, policy())
                self.assertEqual(effective_token_limit(settings), expected)

    def test_application_refuses_overspend_after_switch_and_restart(self):
        app = Application(self.root / "app")
        self.addCleanup(app.shutdown)
        app.store.save({**routed(), **policy()})
        paths = create_demo(self.root / "demo")
        paths.pop("plan_path")
        with patch.object(app, "_launch"):
            run = app.start({**paths, "execution_mode": "agentic"})["run_id"]
        initial = app.record(run)["settings"]
        path = app._run_path(run) / "model-budget.sqlite"
        ledger = SharedBudget.for_run(path, initial)
        ledger.reserve("past", 1)
        spent = ledger.snapshot()
        with patch.object(ProviderGateway, "_http") as outbound:
            app._run(run, threading.Event())
            self.assertEqual(app.record(run)["status"], "waiting")
            self.assertEqual(app.record(run)["issues"][0]["category"], "model_budget_exhausted")
            app.store.save({**app.store.get(), **policy("3.4", "21")})
            requested = copy.deepcopy(initial)
            requested["profiles"][0]["model"] = "new-model"
            with patch.object(app, "_launch"):
                for different in (policy("", ""), policy("0.000030", "5")):
                    with self.assertRaisesRegex(ValueError, "original execution limits"):
                        app.reconfigure(run, {**requested, **different})
                # A legacy switching client omits the pair. Keep the retained
                # limits separately from the changed global future preferences.
                for field in policy():
                    requested.pop(field)
                app.reconfigure(run, requested)
            self.assertEqual(app.store.get()["max_run_cost_usd"], "3.4")
            self.assertEqual(validate_history(app.record(run)), initial)
            app.shutdown()
            resumed = Application(self.root / "app")
            self.addCleanup(resumed.shutdown)
            resumed._run(run, threading.Event())
            record = resumed.record(run)
            self.assertEqual(record["settings"]["profiles"][0]["model"], "new-model")
            self.assertEqual(record["settings"]["max_run_cost_usd"], policy()["max_run_cost_usd"])
            self.assertEqual(record["status"], "waiting")
            self.assertFalse(record["issues"][0]["request_sent"])
            self.assertEqual(spent, SharedBudget.for_run(path, record["settings"]).snapshot())
            outbound.assert_not_called()


if __name__ == "__main__":
    unittest.main()
