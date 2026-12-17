"""Cancel a real, pending offline library import before it can modify the runtime."""
import json
from pathlib import Path
import tempfile
import unittest

from engine.tests.test_paired_models import data_pack
from getittaxed.control_service import Control
from getittaxed.service import Application
from scripts.measure_control_coverage import verified


class PairedProvisioningCancel(unittest.TestCase):
    def test_interrupted_import_keeps_original_pack_and_runtime(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary).resolve()
            source = home / "input"
            source.mkdir()
            payload, entry = data_pack()
            archive = source / "data.gitml"
            archive.write_bytes(payload)
            app = Application(home / "user", recover=False)
            try:
                grant = dict(confirmed=True, full_control=True, share_results=True, autonomous=True,
                             source_path=str(source))
                control = Control(app, grant, lambda: True, lambda op, p: self.fail("Unexpected review " + op.name))
                app.dispatch("intelligence.provisioning.configure", {"sources": [entry]})
                before = control.call("query", {"operation": "intelligence.runtime.status"})["packs"]
                # Serialize only the admission step. The actual worker can open
                # the archive but cannot commit the import until this lock exits.
                with app.intelligence.lock:
                    launch = control.call("execute", {"operation": "intelligence.provisioning.import",
                        "parameters": {"path": str(archive), "sha256": entry["sha256"], "consent": True}})
                    active = control.call("query", {"operation": "intelligence.provisioning.status"})
                    self.assertTrue(active["busy"])
                    self.assertEqual(active["job"]["id"], launch["job_id"])
                    self.assertEqual(active["job"]["state"], "running")
                    receipt = control.call("execute", {"operation": "intelligence.provisioning.cancel"})
                    self.assertEqual(receipt["status"], "cancellation_requested")
                app.ml_provisioner.thread.join(timeout=30)
                self.assertFalse(app.ml_provisioner.thread.is_alive())
                after = control.call("query", {"operation": "intelligence.provisioning.status"})
                self.assertFalse(after["busy"])
                self.assertEqual(after["job"]["id"], launch["job_id"])
                self.assertEqual(after["job"]["state"], "cancelled")
                persisted = json.loads(app.ml_provisioner.path.read_bytes())
                self.assertEqual(persisted["job"], after["job"])
                self.assertEqual(control.call("query", {"operation": "intelligence.runtime.status"})["packs"], before)
                self.assertEqual(archive.read_bytes(), payload)
                verified("intelligence.provisioning.cancel")
            finally:
                app.shutdown()
