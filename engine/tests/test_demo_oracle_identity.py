"""Regression: the native oracle must check the actual demonstration, not a later probe."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "verify_demo.py"
spec = importlib.util.spec_from_file_location("independent_demo_oracle", SCRIPT)
oracle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oracle)


class DemoOracleIdentityTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def put(self, char, *, demo=True, status="verified", date="2026-01-01T00:00:00+00:00"):
        identity = char * 32
        record = {"run_id": identity, "demonstration": demo, "status": status,
                  "created_at": date, "reports": [], "summary": {}}
        path = self.root / "runs" / identity / "run.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record), encoding="utf-8")
        return record

    def receipt(self, record):
        (self.root / "desktop-integration.json").write_text(json.dumps({"audit": record}), encoding="utf-8")

    def test_desktop_receipt_binds_exact_original_demo_despite_later_probe(self):
        initial = self.put("a")
        self.put("b", date="2026-01-02T00:00:00+00:00")
        self.put("c", demo=False, status="waiting", date="2026-01-03T00:00:00+00:00")
        self.receipt(initial)
        self.assertEqual(initial, oracle.select_demo_record(self.root))

    def test_desktop_receipt_cannot_substitute_older_success_for_failure(self):
        self.put("a")
        failed = self.put("b", status="failed")
        self.receipt(failed)
        self.assertEqual("failed", oracle.select_demo_record(self.root)["status"])
        with self.assertRaises(AssertionError):
            oracle.verify(self.root)

    def test_receipt_missing_or_changed_audit_fails(self):
        record = self.put("a")
        self.receipt({**record, "status": "partial"})
        with self.assertRaises(AssertionError):
            oracle.select_demo_record(self.root)
        self.receipt({**record, "run_id": "b" * 32})
        with self.assertRaises(FileNotFoundError):
            oracle.select_demo_record(self.root)

    def test_receipt_for_non_demo_fails(self):
        self.receipt(self.put("a", demo=False))
        with self.assertRaises(AssertionError):
            oracle.select_demo_record(self.root)

    def test_cli_chooses_latest_demo_even_if_failed(self):
        self.put("a")
        latest = self.put("b", status="partial", date="2026-01-02T00:00:00+00:00")
        self.put("c", demo=False, status="waiting", date="2026-01-03T00:00:00+00:00")
        self.assertEqual(latest, oracle.select_demo_record(self.root))
        with self.assertRaises(AssertionError):
            oracle.verify(self.root)


if __name__ == "__main__":
    unittest.main()
