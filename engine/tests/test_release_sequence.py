"""Release ordering gates use fixtures; real Windows delivery is a separate job."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from getittaxed import __version__


REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "scripts"))
SPEC = importlib.util.spec_from_file_location(
    "release_sequence", REPOSITORY / "scripts/published_release_history.py")
HISTORY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(HISTORY)


class ReleaseSequenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        # Existing fixtures model the 0.5 publication boundary. The real
        # registry now also contains the subsequently published 0.5 clients.
        baseline = {version: value for version, value in HISTORY.PUBLISHED_PORTABLES.items()
                    if HISTORY.version_components(version) < (0, 5, 0)}
        context = patch.dict(HISTORY.PUBLISHED_PORTABLES, baseline, clear=True)
        context.start(); self.addCleanup(context.stop)

    def fixture(self, target="0.5.0", active="0.5.0", manifest="0.5.0"):
        metadata = self.root / "publisher" / ("v" + target)
        metadata.mkdir(parents=True)
        (self.root / "updates").mkdir()
        (self.root / "publisher/current.json").write_text(json.dumps({"version": target}))
        # These are sequencing fixtures, not signatures or live delivery evidence.
        intended = {"release": {"version": target}, "signature": "sequencing-fixture"}
        (metadata / "feed.json").write_text(json.dumps(intended))
        (metadata / "manifest.json").write_text(json.dumps({"version": manifest}))
        activated = {"release": {"version": active}, "signature": "sequencing-fixture"}
        path = "updates/stable-v2.json" if HISTORY.version_components(target) >= (0, 6, 0) else "updates/stable.json"
        (self.root / path).write_text(json.dumps(activated))
        if path.endswith("stable-v2.json"):
            legacy = self.root / "publisher/v0.5.0/feed.json"
            legacy.parent.mkdir(parents=True)
            legacy.write_text('{"synthetic_original_key_feed":"preserved"}\n')
            (self.root / "updates/stable.json").write_bytes(legacy.read_bytes())

    def test_code_merge_cannot_certify_same_version_as_an_upgrade(self):
        self.fixture(target="0.2.0", active="0.2.0", manifest="0.2.0")
        with self.assertRaisesRegex(ValueError, "must be newer.*0.2.0"):
            HISTORY.delivery_target(self.root)

    def test_signed_metadata_waits_for_matching_activated_feed(self):
        self.multi_arch_fixture()
        (self.root / "updates/stable.json").write_text(json.dumps({"release": {"version": "0.2.0"}}))
        with self.assertRaisesRegex(ValueError, "has not been activated"):
            HISTORY.delivery_target(self.root)

    def test_package_identity_must_match_feed(self):
        metadata, _ = self.multi_arch_fixture()
        (metadata / "x64/manifest.json").write_text(json.dumps({"version": "0.2.0", "platform": "win-x64"}))
        with self.assertRaisesRegex(ValueError, "different versions"):
            HISTORY.delivery_target(self.root)

    def test_activated_newer_target_is_pinned_for_manual_revalidation(self):
        self.multi_arch_fixture()
        self.assertEqual(HISTORY.delivery_target(self.root, "0.5.0"), "0.5.0")
        with self.assertRaisesRegex(ValueError, "differs from publisher target"):
            HISTORY.delivery_target(self.root, "0.6.0")
        active = self.root / "updates/stable.json"
        modified = json.loads(active.read_text())
        modified["signature"] = "different-commitment"
        active.write_text(json.dumps(modified))
        with self.assertRaisesRegex(ValueError, "has not been activated"):
            HISTORY.delivery_target(self.root)

    def test_current_generation_cannot_omit_the_entire_platform_population(self):
        self.fixture()
        with self.assertRaisesRegex(ValueError, "every exact signed platform"):
            HISTORY.delivery_target(self.root, "0.5.0")

    def test_pre_platform_generation_retains_its_legacy_readiness_layout(self):
        self.fixture(target="0.2.0", active="0.2.0", manifest="0.2.0")
        with patch.dict(HISTORY.PUBLISHED_PORTABLES, {"0.1.0": "0" * 64}, clear=True):
            self.assertEqual(HISTORY.delivery_target(self.root, "0.2.0"), "0.2.0")

    def test_next_release_requires_the_actual_published_x86_client_on_explicit_wow64(self):
        recorded = {"asset": "GetItTaxed-0.4.0-Windows-x86.zip", "sha256": "1" * 64}
        with patch.dict(HISTORY.PUBLISHED_CLIENTS, {"0.4.0": {"win-x86": recorded}}):
            try:
                cases = HISTORY.previous_client_matrix("0.5.0")["include"]
            except ValueError as exc:
                self.fail("The next release lost its recorded x86 upgrade case: " + str(exc))
        x86 = [item for item in cases if item["platform"] == "win-x86" and item["from_version"] == "0.4.0"]
        self.assertEqual(x86, [{"case": "0.4.0-win-x86", "from_version": "0.4.0", "platform": "win-x86",
                               "architecture": "x86", "runner": "windows-2022",
                               "execution_mode": "wow64_compatibility", **recorded}])
        self.assertTrue(all(item["execution_mode"] == "native" for item in cases if item["platform"] == "win-x64" or item["platform"] == "win-arm64"))
        self.assertTrue(all(item["execution_mode"] == "matching_linux_abi" for item in cases if item["platform"].startswith("linux-")))

    def test_client_harness_starts_without_current_engine_or_site_packages(self):
        environment = dict(os.environ, PYTHONPATH="")
        result = subprocess.run(
            [sys.executable, "-S", str(REPOSITORY / "scripts/verify_online_update.py"), "--help"],
            env=environment, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--from-version", result.stdout)

    def test_050_adds_all_five_actual_041_clients_without_removing_six_older_gates(self):
        original = HISTORY.previous_client_matrix("0.4.0")["include"]
        current = HISTORY.previous_client_matrix("0.5.0", published_version="0.4.1")["include"]
        self.assertEqual(len(current), 11)
        self.assertEqual(current[:len(original)], original)
        latest = {row["platform"]: row for row in current if row["from_version"] == "0.4.1"}
        self.assertEqual(set(latest), {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        self.assertEqual(latest["win-x86"]["runner"], "windows-2022")
        self.assertEqual(latest["win-x86"]["architecture"], "x86")
        self.assertEqual(latest["win-x86"]["execution_mode"], "wow64_compatibility")
        self.assertEqual(latest["win-arm64"]["runner"], "windows-11-arm")
        self.assertEqual(latest["linux-arm64"]["runner"], "ubuntu-24.04-arm")
        self.assertTrue(all(row["sha256"] == HISTORY.PUBLISHED_CLIENTS["0.4.1"][platform]["sha256"]
                            for platform, row in latest.items()))

    def test_active_published_baseline_cannot_be_omitted_or_partially_registered(self):
        with patch.dict(HISTORY.PUBLISHED_CLIENTS, {"0.4.1": {"win-x64": HISTORY.PUBLISHED_CLIENTS["0.4.1"]["win-x64"]}}):
            with self.assertRaisesRegex(ValueError, "missing exact historical"):
                HISTORY.previous_client_matrix("0.5.0", published_version="0.4.1")
        with patch.dict(HISTORY.PUBLISHED_CLIENTS, {"0.5.0": {}}), self.assertRaisesRegex(ValueError, "missing exact historical"):
            HISTORY.previous_client_matrix("0.6.0", published_version="0.5.0")
        self.assertEqual(len(HISTORY.previous_client_matrix("0.6.0", published_version="0.5.0")["include"]), 16)
        # A publisher rerun after successful feed activation remains possible.
        self.assertEqual(len(HISTORY.previous_client_matrix("0.5.0", published_version="0.5.0")["include"]), 11)

    def test_publication_receipt_rejects_draft_different_digest_and_incomplete_assets(self):
        entry = next(row for row in json.loads((REPOSITORY / "packaging/published-clients.json").read_text())["releases"]
                     if row["version"] == "0.4.1")
        HISTORY.validate_publication(entry["publication"], "0.4.1", entry["portables"])
        for change in ("draft", "digest", "missing", "foreign_url", "duplicate"):
            with self.subTest(change=change):
                observed = json.loads(json.dumps(entry["publication"]))
                if change == "draft":
                    observed["draft"] = True
                elif change == "digest":
                    observed["assets"][0]["digest"] = "sha256:" + "0" * 64
                elif change == "missing":
                    observed["assets"].pop()
                elif change == "foreign_url":
                    observed["assets"][0]["browser_download_url"] = "https://example.invalid/other.zip"
                else:
                    observed["assets"].append(observed["assets"][0])
                with self.assertRaises(ValueError):
                    HISTORY.validate_publication(observed, "0.4.1", entry["portables"])

    def test_published_registry_retains_old_windows_and_every_real_six_platform_client(self):
        history = HISTORY.load_published_clients()
        self.assertEqual(set(history), {"0.1.0", "0.2.0", "0.3.0", "0.4.1", "0.5.0", "0.6.0", "0.7.0", "0.7.1", "0.7.2", "0.8.0", "0.8.1", "0.8.2", "0.8.3", "0.9.0", "0.9.1", "0.9.2", "0.9.3"})
        self.assertEqual(set(history["0.6.0"]), {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        self.assertEqual(len(HISTORY.previous_client_matrix("0.7.0", published_version="0.6.0")["include"]), 21)
        current = HISTORY.previous_client_matrix("0.7.1", published_version="0.7.0")["include"]
        self.assertEqual(len(current), 26)
        latest = {item["platform"]: item for item in current if item["from_version"] == "0.7.0"}
        self.assertEqual(set(latest), {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        self.assertEqual(latest["win-x86"]["execution_mode"], "wow64_compatibility")
        self.assertEqual(set(HISTORY.load_published_installers()["0.7.0"]), {"win-x64", "win-arm64", "win-x86"})
        with self.assertRaisesRegex(ValueError, "must be newer.*0.7.0"):
            HISTORY.require_newer_release("0.7.0", history)
        self.assertEqual(set(history["0.5.0"]), {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        self.assertEqual(set(history["0.3.0"]), {"win-x64", "win-arm64", "linux-x64", "linux-arm64", "osx-x64", "osx-arm64"})
        self.assertNotIn("win-x86", history["0.3.0"], "A new target has no fictional previous published application")
        matrix = HISTORY.previous_client_matrix("0.4.0")["include"]
        self.assertEqual(len(matrix), 6)
        self.assertEqual(len(HISTORY.previous_client_matrix("0.4.0", include_retired=True)["include"]), 8)
        self.assertEqual(len({case["case"] for case in matrix}), 6)
        self.assertFalse(any(case["platform"].startswith("osx-") for case in matrix))
        self.assertTrue(all(case["sha256"] == history[case["from_version"]][case["platform"]]["sha256"] for case in matrix))
        with self.assertRaisesRegex(ValueError, "must be newer.*0.3.0"):
            HISTORY.require_newer_release("0.3.0")

    def test_091_starts_from_the_reissued_windows_10_compatible_packages(self):
        corrected = json.loads((REPOSITORY / "publisher/v0.9.0/compatibility.json").read_bytes())["sha256"]
        for population in (HISTORY.load_published_clients(), HISTORY.load_published_installers()):
            self.assertEqual(set(population["0.9.0"]), {"win-arm64", "win-x64"})
            for item in population["0.9.0"].values():
                self.assertEqual(item["sha256"], corrected[item["asset"]])
        cases = HISTORY.previous_client_matrix("0.9.1", published_version="0.9.0")["include"]
        self.assertEqual({(item["from_version"], item["platform"]) for item in cases},
                         {("0.9.0", "win-x64"), ("0.9.0", "win-arm64")})

    def test_092_requires_every_stable_v3_client_and_isolates_the_successor(self):
        from release_trust import activation_paths, migration_matrix, upgrade_matrix
        from verify_candidate_transition import baseline
        windows = {"win-x64", "win-arm64"}
        cases = upgrade_matrix("0.9.2")["include"]
        self.assertEqual(len(cases), 4)
        self.assertEqual({(item["from_version"], item["platform"]) for item in cases},
                         {(old, platform) for old in ("0.9.0", "0.9.1") for platform in windows})
        self.assertEqual(baseline("0.9.2"), "0.9.1")
        self.assertEqual(set(HISTORY.load_published_installers()["0.9.1"]), windows)
        for case in cases:
            self.assertEqual(case["to_version"], "0.9.2")
            self.assertEqual(case["execution_mode"], "native")
            previous = HISTORY.PUBLISHED_CLIENTS[case["from_version"]][case["platform"]]
            self.assertEqual((case["asset"], case["sha256"]), (previous["asset"], previous["sha256"]))
        with self.assertRaisesRegex(ValueError, "impersonate"):
            migration_matrix("0.9.2")
        from release_trust import PUBLISHED_CLIENTS as trust_clients
        historical = {v: clients for v, clients in trust_clients.items() if v != "0.9.3"}
        with patch.dict(trust_clients, historical, clear=True):
            self.assertEqual({(case["platform"], case["acceptance_version"])
                              for case in migration_matrix("0.9.2")["include"]},
                             {(platform, "0.9.3") for platform in windows})
        self.assertEqual([path.name for path in activation_paths("0.9.2")], ["stable-v3.json"])

    def test_093_requires_every_stable_v3_client_and_isolates_the_successor(self):
        from release_trust import activation_paths, migration_matrix, upgrade_matrix
        from verify_candidate_transition import baseline
        windows = {"win-x64", "win-arm64"}
        cases = upgrade_matrix("0.9.3")["include"]
        self.assertEqual(len(cases), 6)
        self.assertEqual({(item["from_version"], item["platform"]) for item in cases},
                         {(old, platform) for old in ("0.9.0", "0.9.1", "0.9.2") for platform in windows})
        self.assertEqual(baseline("0.9.3"), "0.9.2")
        self.assertEqual(set(HISTORY.load_published_installers()["0.9.2"]), windows)
        for case in cases:
            self.assertEqual(case["to_version"], "0.9.3")
            self.assertEqual(case["execution_mode"], "native")
            previous = HISTORY.PUBLISHED_CLIENTS[case["from_version"]][case["platform"]]
            self.assertEqual((case["asset"], case["sha256"]), (previous["asset"], previous["sha256"]))
        self.assertEqual({(case["platform"], case["acceptance_version"])
                          for case in migration_matrix("0.9.3")["include"]},
                         {(platform, "0.9.4") for platform in windows})
        self.assertEqual([path.name for path in activation_paths("0.9.3")], ["stable-v3.json"])

    def test_094_requires_all_stable_v3_clients_and_disposable_095(self):
        from release_trust import activation_paths, migration_matrix, upgrade_matrix
        from verify_candidate_transition import baseline
        windows = {"win-x64", "win-arm64"}
        cases = upgrade_matrix("0.9.4")["include"]
        self.assertEqual({(case["from_version"], case["platform"]) for case in cases},
                         {(version, platform) for version in ("0.9.0", "0.9.1", "0.9.2", "0.9.3") for platform in windows})
        self.assertEqual(len(cases), 8)
        self.assertEqual(baseline("0.9.4"), "0.9.3")
        self.assertEqual(set(HISTORY.load_published_installers()["0.9.3"]), windows)
        for case in cases:
            self.assertEqual(case["to_version"], "0.9.4")
            self.assertEqual(case["sha256"], HISTORY.PUBLISHED_CLIENTS[case["from_version"]][case["platform"]]["sha256"])
        self.assertEqual({(case["platform"], case["acceptance_version"])
                          for case in migration_matrix("0.9.4")["include"]},
                         {(platform, "0.9.5") for platform in windows})
        self.assertEqual([path.name for path in activation_paths("0.9.4")], ["stable-v3.json"])

    def test_072_upgrade_includes_the_original_071_published_clients(self):
        cases = HISTORY.previous_client_matrix("0.7.2", published_version="0.7.1")["include"]
        self.assertEqual(len(cases), 31)
        immediate = {row["platform"]: row for row in cases if row["from_version"] == "0.7.1"}
        self.assertEqual(set(immediate), {"win-x64", "win-arm64", "win-x86", "linux-x64", "linux-arm64"})
        for platform, client in HISTORY.PUBLISHED_CLIENTS["0.7.1"].items():
            self.assertEqual(immediate[platform]["asset"], client["asset"])
            self.assertEqual(immediate[platform]["sha256"], client["sha256"])
        self.assertEqual(immediate["win-x86"]["execution_mode"], "wow64_compatibility")
        self.assertEqual(set(HISTORY.load_published_installers()["0.7.1"]), {"win-x64", "win-arm64", "win-x86"})
        with self.assertRaisesRegex(ValueError, "must be newer.*0.7.1"):
            HISTORY.require_newer_release("0.7.1", HISTORY.PUBLISHED_CLIENTS)

    def test_registry_rejects_relabelled_provenance_portable_and_modified_provenance(self):
        import shutil
        registry = self.root / "packaging/published-clients.json"
        registry.parent.mkdir()
        original = json.loads((REPOSITORY / "packaging/published-clients.json").read_text())
        provenance = self.root / "publisher/v0.3.0/build-provenance.json"
        provenance.parent.mkdir(parents=True)
        shutil.copyfile(REPOSITORY / "publisher/v0.3.0/build-provenance.json", provenance)
        registry.write_text(json.dumps(original))
        self.assertEqual(HISTORY.load_published_clients(registry), HISTORY.PUBLISHED_CLIENTS)
        altered = json.loads(json.dumps(original))
        next(r for r in altered["releases"] if r["version"] == "0.3.0")["portables"]["win-x64"]["sha256"] = "0" * 64
        registry.write_text(json.dumps(altered))
        with self.assertRaisesRegex(ValueError, "differs from.*provenance"):
            HISTORY.load_published_clients(registry)
        registry.write_text(json.dumps(original))
        provenance.write_bytes(provenance.read_bytes() + b"\n")
        with self.assertRaisesRegex(ValueError, "provenance digest changed"):
            HISTORY.load_published_clients(registry)

    def test_windows_checkout_retains_exact_published_provenance_and_signature_bytes(self):
        # Exercise Git's actual checkout conversion with the repository's rules,
        # rather than making hash verification accept normalized text.
        def git(*args):
            return subprocess.run(["git", "-C", str(self.root), *args], check=True,
                                  capture_output=True, timeout=30)
        git("init", "--quiet")
        git("config", "core.autocrlf", "true")
        (self.root / ".gitattributes").write_bytes((REPOSITORY / ".gitattributes").read_bytes())
        values = {"publisher/v0.3.0/build-provenance.json": b'{\n  "synthetic": true\n}\n',
                  "publisher/v0.3.0/manifest.sig": b"synthetic-exact-signature-input\n"}
        for name, data in values.items():
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        git("add", ".gitattributes", *values)
        for name in values:
            (self.root / name).unlink()
        git("checkout-index", "--all", "--force")
        self.assertEqual(values, {name: (self.root / name).read_bytes() for name in values})

    def multi_arch_fixture(self, version="0.5.0"):
        self.fixture(target=version, active=version, manifest=version)
        metadata = self.root / "publisher" / ("v" + version)
        (metadata / "manifest.json").unlink()
        envelopes = {}
        # Keep this fixture independent of the implementation's platform map:
        # the readiness gate must account for every actual release directory.
        platforms = {"win-x64": "x64", "win-arm64": "arm64", "win-x86": "x86",
                     "linux-x64": "linux-x64", "linux-arm64": "linux-arm64"}
        if HISTORY.version_components(version) >= (0, 9, 0):
            platforms = {"win-x64": "x64", "win-arm64": "arm64"}
        for platform, directory in platforms.items():
            if HISTORY.version_components(version) >= (0, 8, 0) and platform.startswith("linux-"):
                folder = self.root / "publisher/v0.7.2" / directory
                folder.mkdir(parents=True)
                payload = (REPOSITORY / "publisher/v0.7.2" / directory / "feed.json").read_bytes()
                (folder / "feed.json").write_bytes(payload)
                envelopes[platform] = json.loads(payload)
                continue
            folder = metadata / directory
            folder.mkdir()
            release = {"version": version, "platform": platform, "sha256": platform * 8,
                       "download_url": "https://publisher.example/" + platform, "release_notes": "sequencing only"}
            envelopes[platform] = {"release": release, "signature": "sequencing-" + platform}
            (folder / "manifest.json").write_text(json.dumps({"version": version, "platform": platform}))
            (folder / "feed.json").write_text(json.dumps(envelopes[platform]))
        combined = {"release": {key: envelopes["win-x64"]["release"][key] for key in ("version", "sha256", "download_url", "release_notes")},
                    "signature": "legacy-sequencing", "releases": envelopes}
        (metadata / "feed.json").write_text(json.dumps(combined))
        active = "stable-v2.json" if HISTORY.version_components(version) >= (0, 6, 0) else "stable.json"
        (self.root / "updates" / active).write_text(json.dumps(combined))
        if HISTORY.version_components(version) >= (0, 9, 0):
            (self.root / "updates/stable-v3.json").write_text(json.dumps(combined))
            if version != '0.9.0':
                transition = self.root / "publisher/v0.9.0/feed.json"
                transition.parent.mkdir(parents=True)
                transition.write_text('{"release":{"version":"0.9.0"}}')
                (self.root / "updates/stable-v2.json").write_bytes(transition.read_bytes())
        return metadata, combined

    def test_080_requires_all_windows_upgrades_and_unchanged_deferred_feeds(self):
        from release_trust import migration_matrix, upgrade_matrix
        windows = {"win-x64", "win-arm64", "win-x86"}
        self.assertEqual(set(HISTORY.release_platform_directories("0.8.0")), windows)
        self.assertEqual({i["platform"] for i in upgrade_matrix("0.8.3")["include"] if i["from_version"] == "0.8.2"}, windows)
        self.assertEqual({i["platform"] for i in upgrade_matrix("0.8.2")["include"] if i["from_version"] == "0.8.1"}, windows)
        self.assertEqual({i["platform"] for i in upgrade_matrix("0.8.1")["include"] if i["from_version"] == "0.8.0"}, windows)
        with self.assertRaisesRegex(ValueError, "impersonate"):
            migration_matrix("0.8.0")  # Its successor is now a real, published client.
        self.assertEqual({i["platform"] for i in migration_matrix("0.8.3")["include"]}, windows)
        expected = {(v, p) for v, platforms in HISTORY.PUBLISHED_CLIENTS.items() for p in platforms
                    if p in windows and v != "0.5.0" and HISTORY.version_components(v) < (0, 8, 0)}
        self.assertEqual({(i["from_version"], i["platform"]) for i in upgrade_matrix("0.8.0")["include"]}, expected)
        root, feed = self.multi_arch_fixture("0.8.0")
        feed["releases"]["linux-x64"]["release"]["version"] = "0.8.0"
        (root / "feed.json").write_text(json.dumps(feed))
        (self.root / "updates/stable-v2.json").write_text(json.dumps(feed))
        with self.assertRaisesRegex(ValueError, "every exact signed"):
            HISTORY.delivery_target(self.root)

    def test_090_windows_64_only_transition(self):
        from release_trust import activation_paths, migration_matrix, upgrade_matrix
        windows = {"win-x64", "win-arm64"}
        self.assertEqual(set(HISTORY.release_platform_directories("0.9.0")), windows)
        self.assertEqual(set(HISTORY.release_platform_directories("1.0.0")), windows)
        self.assertEqual(HISTORY.deferred_feeds(self.root, "0.9.0"), {})
        self.assertEqual(HISTORY.minimum_client("0.9.0", "win-x64"), "0.8.3")
        self.assertEqual(HISTORY.minimum_client("0.9.1", "win-arm64"), "0.9.0")
        for retired in ("win-x86", "osx-x64", "linux-arm64"):
            with self.assertRaises(ValueError):
                HISTORY.minimum_client("0.9.0", retired)
        cases = upgrade_matrix("0.9.0")["include"]
        self.assertEqual({(i["from_version"], i["platform"]) for i in cases}, {("0.8.3", p) for p in windows})
        self.assertEqual({i["runner"] for i in cases}, {"windows-2025","windows-11-arm"})
        self.assertTrue(all(i["execution_mode"] == "native" for i in cases))
        with self.assertRaisesRegex(ValueError, "actually published"):
            migration_matrix("0.9.0")  # Its original acceptance-only version is now a real release.
        self.assertEqual([p.name for p in activation_paths("0.9.0")], ["stable-v3.json", "stable-v2.json"])
        self.assertEqual([p.name for p in activation_paths("0.9.1")], ["stable-v3.json"])
        metadata, combined = self.multi_arch_fixture("0.9.0")
        self.assertEqual(HISTORY.delivery_target(self.root), "0.9.0")
        v2 = self.root / "updates/stable-v2.json"
        v2.write_text("{}")
        with self.assertRaisesRegex(ValueError, "must stop"):
            HISTORY.delivery_target(self.root)
        v2.write_bytes((metadata / "feed.json").read_bytes())
        (metadata / "x86").mkdir()
        with self.assertRaisesRegex(ValueError, "outside"):
            HISTORY.delivery_target(self.root)

    def test_future_feeds_keep_the_windows_transition_fixed(self):
        metadata, combined = self.multi_arch_fixture("0.9.1")
        self.assertEqual(HISTORY.delivery_target(self.root), "0.9.1")
        (self.root / "updates/stable-v2.json").write_bytes((metadata / "feed.json").read_bytes())
        with self.assertRaisesRegex(ValueError, "must stop"):
            HISTORY.delivery_target(self.root)
        with patch.dict(HISTORY.PUBLISHED_CLIENTS, {"0.9.0": {
                p: {"asset": p + ".zip", "sha256": "1"*64} for p in ("win-x64","win-arm64")}}):
            later = HISTORY.previous_client_matrix("0.9.1",published_version="0.9.0")["include"]
            self.assertEqual({item["from_version"] for item in later}, {"0.9.0"})

    def test_windows_linux_layout_requires_all_exact_platform_metadata_entries(self):
        metadata, combined = self.multi_arch_fixture(__version__)
        self.assertEqual(HISTORY.delivery_target(self.root, __version__), __version__)
        # This is the first distribution job: no current engine or third-party
        # package is installed yet, so the readiness command must remain stdlib.
        command = subprocess.run(
            [sys.executable, "-S", str(REPOSITORY / "scripts/published_release_history.py"),
             "--repository-root", str(self.root), "--expected-version", __version__],
            env=dict(os.environ, PYTHONPATH=""), cwd=self.root,
            capture_output=True, text=True, timeout=30)
        self.assertEqual(command.returncode, 0, command.stderr)
        self.assertEqual(command.stdout.strip(), __version__)
        altered = json.loads((metadata / "arm64/feed.json").read_text())
        altered["signature"] = "different-platform-commitment"
        (metadata / "arm64/feed.json").write_text(json.dumps(altered))
        with self.assertRaisesRegex(ValueError, "committed signed platform"):
            HISTORY.delivery_target(self.root)
        (metadata / "arm64/feed.json").write_text(json.dumps(combined["releases"]["win-arm64"]))
        for platform in tuple(combined["releases"]):
            with self.subTest(missing_platform=platform):
                incomplete = json.loads(json.dumps(combined))
                del incomplete["releases"][platform]
                (metadata / "feed.json").write_text(json.dumps(incomplete))
                (self.root / "updates/stable-v2.json").write_text(json.dumps(incomplete))
                with self.assertRaisesRegex(ValueError, "every exact signed"):
                    HISTORY.delivery_target(self.root)

    def test_x86_entry_and_metadata_must_be_present_together(self):
        metadata, combined = self.multi_arch_fixture()
        folder = metadata / "x86"
        removed = combined["releases"].pop("win-x86")
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        with self.assertRaisesRegex(ValueError, "every exact signed"):
            HISTORY.delivery_target(self.root)
        combined["releases"]["win-x86"] = removed
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        self.assertEqual(HISTORY.delivery_target(self.root), "0.5.0")
        folder.rename(metadata / "misplaced-x86")
        with self.assertRaisesRegex(ValueError, "win-x86.*directory"):
            HISTORY.delivery_target(self.root)

    def test_windows_linux_readiness_rejects_wrong_directory_platform_and_version(self):
        metadata, combined = self.multi_arch_fixture()
        folder = metadata / "linux-arm64"
        misplaced = metadata / "linux-aarch64"
        folder.rename(misplaced)
        with self.assertRaisesRegex(ValueError, "linux-arm64.*directory"):
            HISTORY.delivery_target(self.root)
        misplaced.rename(folder)
        for filename in ("manifest.json", "feed.json"):
            with self.subTest(filename=filename):
                path = folder / filename
                original = path.read_text()
                altered = json.loads(original)
                identity = altered if filename == "manifest.json" else altered["release"]
                identity["platform"] = "osx-arm64"
                path.write_text(json.dumps(altered))
                with self.assertRaisesRegex(ValueError, "different architecture"):
                    HISTORY.delivery_target(self.root)
                identity["platform"] = "linux-arm64"
                identity["version"] = "0.6.0"
                path.write_text(json.dumps(altered))
                with self.assertRaisesRegex(ValueError, "different versions"):
                    HISTORY.delivery_target(self.root)
                path.write_text(original)
        self.assertEqual(HISTORY.delivery_target(self.root), "0.5.0")

    def test_windows_linux_readiness_preserves_the_exact_legacy_x64_release(self):
        metadata, combined = self.multi_arch_fixture()
        legacy = {key: combined["releases"]["win-x64"]["release"][key]
                  for key in ("version", "sha256", "download_url", "release_notes")}
        self.assertEqual(combined["release"], legacy)
        self.assertNotIn("platform", combined["release"])
        self.assertEqual(HISTORY.delivery_target(self.root), "0.5.0")
        combined["release"]["sha256"] = "different signed x64 commitment"
        (metadata / "feed.json").write_text(json.dumps(combined))
        (self.root / "updates/stable.json").write_text(json.dumps(combined))
        with self.assertRaisesRegex(ValueError, "exact x64"):
            HISTORY.delivery_target(self.root)


if __name__ == "__main__":
    unittest.main()
