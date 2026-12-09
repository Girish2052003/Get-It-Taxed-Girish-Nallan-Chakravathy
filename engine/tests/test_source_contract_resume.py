"""A source-reader incompatibility pauses before dispatch or report publication."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from getittaxed import service
from getittaxed.sources import SourceCompatibilityError
from scripts import benchmark_complete_audit as bench
from scripts.benchmark_unique_workbooks import generate_corpus

if __package__:
    from .test_service_release import wait_for
else:
    from test_service_release import wait_for


def incompatible_source_worker(data_dir, run_id, cancel, events):
    stage = int((Path(data_dir) / "guard-stage").read_text())
    original = service.verify_inventory_integrity
    checks = []

    def verify(inventory, *, require_current_reader=False):
        checks.append(require_current_reader)
        directory = Path(data_dir) / "runs" / run_id
        (directory / "reader-guard-checks.json").write_text(json.dumps(checks))
        if not require_current_reader:
            raise AssertionError("New audit execution must request current-reader compatibility")
        original(inventory, require_current_reader=True)
        if len(checks) >= stage:
            raise SourceCompatibilityError("v12", "synthetic-source.xlsx",
                                           {"feature": "array_formula", "sheet": "Evidence", "range": "B2:B3"})

    with patch.object(service, "verify_inventory_integrity", verify):
        service._run_process(data_dir, run_id, cancel, events)


class SourceContractResume(unittest.TestCase):
    def test_source_incompatibility_is_waiting_before_dispatch_and_before_publication(self):
        for stage in (1, 2):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                workspace = root / "case"
                generate_corpus(workspace, 2, 2, reserve_bytes=0)
                paths, manifest = bench.create_case(workspace, "0.01")
                app = service.Application(root / "app")
                try:
                    (app.data_dir / "guard-stage").write_text(str(stage))
                    app._process_target = incompatible_source_worker
                    run_id = app.start(paths, authored_requirements=manifest)["run_id"]
                    record = wait_for(app, run_id)
                    directory = app._run_path(run_id)
                    self.assertEqual(record["status"], "waiting", record.get("issues"))
                    self.assertEqual(record["issues"][0]["category"], "source_contract_incompatible")
                    self.assertEqual(record["issues"][0]["recorded_index_version"], "v12")
                    self.assertIn("new audit", record["progress"]["message"])
                    self.assertEqual(json.loads((directory / "reader-guard-checks.json").read_text()), [True] * stage)
                    self.assertEqual(record["reports"], [])
                    self.assertEqual(list(Path(record["output_dir"]).glob("*-VERIFIED.xlsx")), [])
                    self.assertFalse((directory / "failure.txt").exists())
                    self.assertEqual((directory / "plan.json").exists(), stage == 2)
                finally:
                    app.shutdown()


if __name__ == "__main__":
    unittest.main()
