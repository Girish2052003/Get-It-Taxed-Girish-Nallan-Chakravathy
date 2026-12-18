"""Public-key and evidence boundaries of a pre-signing Windows rehearsal."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from verify_candidate_transition import ROOT, test_archive as create_trial
from verify_published_upgrade import validate_upgrade_result
from getittaxed.updates import verify_signature, UpdateError


class CandidateChecks(unittest.TestCase):
    def test_test_signatures_are_not_distributable(self):
        pin = (ROOT / "engine/getittaxed/release-public-key.txt").read_text().strip()
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            key = "app/engine/getittaxed/release-public-key.txt"
            (folder/key).parent.mkdir(parents=True)
            (folder/key).write_text(pin)
            manifest = dict(platform="win-x64", version="0.9.2", min_engine_version="0.9.0",
                            files={key:"a"*64})
            (folder/"manifest.json").write_text(json.dumps(manifest))
            first = create_trial(folder,folder/"first.zip",pin)
            second = create_trial(folder,folder/"second.zip",pin)
            self.assertNotEqual(first, second)
            self.assertEqual((folder/key).read_text(),pin)
            with zipfile.ZipFile(folder/"first.zip") as archive:
                signature = archive.read("signature.ed25519")
                verify_signature(manifest, signature, first)
                self.assertEqual(archive.read(key).decode(),pin)
                for other in (pin,second):
                    with self.assertRaises(UpdateError):
                        verify_signature(manifest, signature, other)
            with self.assertRaises(ValueError):
                create_trial(folder,folder/"rekeyed.zip",second)

    def test_rehearsals_cannot_provide_production_evidence(self):
        for label in ("candidate_only", "ephemeral_test_key"):
            with self.subTest(label=label), self.assertRaisesRegex(ValueError, "publisher trust"):
                validate_upgrade_result({label:True, "passed":True,
                                         "verified":{"production_publisher_signature":True}},
                                        "win-x64","0.9.1","0.9.2")

    def test_isolated_transitions_require_both_versions_and_matching_archives(self):
        from engine.tests.test_published_upgrade_gate import receipt
        from verify_candidate_transition import review_trial, PUBLISHED_CLIENTS
        target = "win-arm64"
        entry = receipt(target, "0.9.1", "0.9.2")
        entry["verified"].update(production_publisher_signature=False,ephemeral_signature=True)
        entry.update(plugin_pairing_retained=True, operations=13, candidate_only=True, ephemeral_test_key=True,
                     candidate_sha256="b"*64, old_portable_sha256=PUBLISHED_CLIENTS["0.9.1"][target]["sha256"])
        self.assertTrue(review_trial(entry, target, "b"*64, 13, version="0.9.2")["verified_rollback"])
        for change in (dict(stages=entry["stages"][:-1]), dict(candidate_sha256="a"*64), dict(operations=11),
                       dict(verified={**entry["verified"],"production_publisher_signature":True}),
                       dict(verified={**entry["verified"],"ephemeral_signature":False}),
                       dict(old_portable_sha256=PUBLISHED_CLIENTS["0.9.0"][target]["sha256"]),
                       dict(old_portable_sha256="c"*64), dict(plugin_pairing_retained=False)):
            with self.subTest(field=next(iter(change))), self.assertRaises(ValueError):
                review_trial({**entry, **change}, target, "b"*64, 13, version="0.9.2")
