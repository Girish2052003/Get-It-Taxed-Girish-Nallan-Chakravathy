"""Synthetic patch staging tests. Actual installed execution belongs to native CI."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import stage_091 as gate
from engine.tests import test_installer_architecture as portable_fixture
from engine.tests.test_published_upgrade_gate import receipt
from published_release_history import PUBLISHED_CLIENTS
from verify_candidate_transition import baseline


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


class PatchDelivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.release = Path(temp.name) / "release-files"
        self.incoming = Path(temp.name) / "incoming"
        self.release.mkdir()
        self.source = "a" * 40
        self.repo = "Test/Fixture"
        self.host = dict(run="42", source=self.source, os="Synthetic", build="20348")
        # These separate native execution gates require real Windows receipts.
        # Only the assembly, artifact bindings and re-admission are under test here.
        for name in ("native_receipts", "verify_engine_population", "installed_alia_source", "installed",
                     "check_installers"):
            self.enterContext(patch.object(gate, name))
        self.enterContext(patch.object(gate, "INSTALLED", {}))
        self.enterContext(patch.object(gate, "check_update", side_effect=lambda _, record: record))
        self.payloads = [self.package(arch) for arch in gate.ARCHES]
        source = {"git_head": self.source, "bundle_sha256": "e" * 64}
        installed = dict(commit=self.source, version=gate.VERSION, run=42, source_sha256=source["bundle_sha256"],
                         native={p["platform"]: {"package_sha256": p["archive_sha256"]}
                                 for p in self.payloads})
        cases = []
        for mode, outage in (("agentic", False), ("agentic", True), ("hybrid", False), ("deterministic", False)):
            case = dict(variant="modes", mode=mode, provider_outage=outage, provider_requests=int(mode == "agentic"),
                        inputs={"template": "b" * 64, "sources": {"input.json": "d" * 64}},
                        status="waiting" if outage else "verified")
            if not outage:
                case.update(actual={"B5": "2.0", "D6": "1"}, expected={"B5": "2.00", "D6": "1"},
                            report_sha256="a" * 64)
            cases.append(case)
        put(self.release / "universal-acceptance.json", dict(
            schema=1, synthetic=True, frozen_commit_required=self.source, source_unchanged=True, source=source,
            sampled_after_capture=True, failures=[], status="passed", cases=cases))
        put(self.release / "workbook-coverage-smt.json", dict(
            solver="4.13.4", source_sha256=gate.sha256(gate.ROOT / "engine/getittaxed/publication.py"),
            grid_sha256={name: gate.sha256(gate.ROOT / "engine/getittaxed" / name) for name in gate.GRID_INPUTS},
            proof_sha256=gate.sha256(gate.ROOT / "scripts/prove_workbook_coverage.py"),
            checks=[dict(obligation=name, counterexample="unsat") for name in gate.OBLIGATIONS],
            aggregate_only_mutant=dict(order=list(gate.publication._COUNTS),
                                       counterexample=[[1, 0, 1, 2, 0, 0], [1, 0, 1, 0, 0, 0]])))
        put(self.release / "bounded-workbook-checks.json", dict(
            schema_version=1, status="passed", source_commit=self.source, source_unchanged=True,
            source_bundle_sha256=source["bundle_sha256"], provider="scripted_loopback",
            cases=96, verified=54, partial=42, results=[
                dict(mode=mode, layout=layout, cents=[l, r], status="partial" if None in (l, r) else "verified",
                     filled=1 if None in (l, r) else 3, requests=int(mode == "agentic"),
                     report_sha256="b" * 64, delivery_sha256="c" * 64, template_sha256="d" * 64, source_sha256="e" * 64)
                for mode in ("agentic", "hybrid", "deterministic") for layout in ("blank", "prefilled")
                for l in (-1, 0, 1, None) for r in (-1, 0, 1, None)]))
        universal = self.incoming / "GetItTaxed-Universal"
        universal.mkdir()
        (universal / gate.SETUP).write_bytes(b"synthetic universal fixture")
        setup = gate.sha256(universal / gate.SETUP)
        installed["installers"] = dict.fromkeys(gate.WINDOWS, setup)
        put(self.release / "installed-assessment.json", installed)
        put(universal / "universal-build.json", dict(version=gate.VERSION, schema=1, assembly_status="compiled",
            x86_included=False, setup_sha256=setup, payloads=self.payloads))
        for case in gate.CASES:
            folder = self.incoming / ("Universal-installer-evidence-" + case)
            put(folder / "install-host.json", self.host)
            put(folder / f"universal-{case}.json", gate.checked_windows_assembly(universal / gate.SETUP))
        model = self.release / "GetItTaxed-synthetic.gitmodel"
        model.write_bytes(b"fixture")
        put(self.release / "ML-Catalogue.json", dict(application_version=gate.VERSION, source_commit=self.source,
            source_dirty=False, packs=[dict(filename=model.name, sha256=gate.sha256(model))]))

    def package(self, arch):
        platform = "win-" + arch
        folder = self.incoming / ("GetItTaxed-Windows-" + arch)
        folder.mkdir(parents=True)
        files, _ = portable_fixture.InstallerPayloadIntegrityTests().fixture(gate.VERSION, platform)
        archive = folder / (gate.package(arch) + ".zip")
        with zipfile.ZipFile(archive, "w") as bundle:
            for name, value in files.items():
                bundle.writestr(name, value)
        (folder / (gate.package(arch) + "-Setup.exe")).write_bytes(b"synthetic native " + arch.encode())
        checked = gate.inspect_portable(archive, platform, gate.VERSION)
        native = self.incoming / ("Windows-validation-evidence-" + arch)
        for name in gate.EVIDENCE:
            put(native / (name + ".json"), {})
        put(native / "managed-runtime-validation.json", {})
        put(native / "native-architecture.json", dict(passed=True, platform=platform, native_execution=True))
        put(native / "portable-integrity.json", checked)
        put(native / "update-validation.json", dict(launcher_sha256=checked["launcher_sha256"]))
        put(native / "build-host.json", dict(self.host, arch=arch))
        put(native / "installed-demo/desktop-integration.json", {"windows_form_bindings": {
            "workspace": {"responsive_layout": {"guided_pages": 11}},
            "taskbar_minimize_restore": True, "page_back_navigation": True, "page_back_update_guard": True,
            "notification_icon_callbacks": "verified" if arch == "x64" else "taskbar_fallback",
            "taskbar_background_fallback": True, "hidden_startup_restore": True,
            "background_preference_roundtrip": True, "taskbar_restore_hidden": True, "background_exit_guards": True,
            "live_activity": {"assistant_live_evidence": True, "assistant_access_editor": True, "audit_idle_policy": True,
                              "assistant_inline_connections": True, "assistant_background_controls": True,
                              "assistant_user_duration": True, "account_pin_isolation": True,
                              "embedded_webview_probe": arch == "x64"}},
            "text_selection": {"drag_range": True, "reverse_drag": True, "binding_preserved": True,
                               "stale_cleared": True, "native_controls_unchanged": True}})
        put(native / "alia-installed.json", {})
        previous = baseline(gate.VERSION)
        trial = receipt(platform, previous, gate.VERSION)
        trial["verified"].update(production_publisher_signature=False, ephemeral_signature=True)
        trial.update(ephemeral_test_key=True, candidate_only=True, plugin_pairing_retained=True,
                     operations=sum(op.effect != "local" for op in gate.OPERATIONS.values()),
                     old_portable_sha256=PUBLISHED_CLIENTS[previous][platform]["sha256"],
                     candidate_sha256=checked["archive_sha256"])
        put(self.incoming / ("Transition-validation-evidence-" + arch) / "candidate-transition.json", trial)
        probe = self.incoming / ("Interactive-update-evidence-" + arch) / "tested"
        put(probe / f"interactive-{arch}.json", dict(passed=True, platform=platform, version=gate.VERSION,
            same_version=True, published_upgrade=False, desktop_ready=True, committed=True, normal_desktop_close=True,
            visible_progress=[93, 100]))
        payload = dict(checked, inspected_binaries=4)
        put(probe / "portable.json", payload)
        return payload

    def stage(self):
        gate.stage(self.incoming, self.release, self.source, 42, self.repo)

    def test_publisher_requires_the_tested_installers_and_bound_evidence(self):
        self.stage()
        (self.release / "GetItTaxed-synthetic.gitmodel").unlink()
        gate.verify(self.release, self.repo)
        for name in (gate.ALIAS, gate.package("arm64") + "-Setup.exe", gate.PATCH, "SHA256SUMS.txt"):
            path = self.release / name
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.subTest(asset=name), self.assertRaises(ValueError):
                gate.verify(self.release, self.repo)
            path.write_bytes(original)

    def test_evidence_from_another_run_or_kernel_cannot_substitute(self):
        path = self.incoming / ("Universal-installer-evidence-" + gate.OLDER) / "install-host.json"
        for change in (dict(build="26100"), dict(source="c" * 40), dict(run="100")):
            put(path, dict(self.host, **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()

    def test_replacement_requires_installed_ui_checks_on_each_architecture(self):
        for arch in gate.ARCHES:
            path = self.incoming / ("Windows-validation-evidence-" + arch) / "installed-demo/desktop-integration.json"
            original = gate.read(path)
            desktop = json.loads(json.dumps(original))
            del desktop["windows_form_bindings"]["live_activity"]["embedded_webview_probe"]
            put(path, desktop)
            with self.assertRaisesRegex(ValueError, "WebView2 runtime observation"):
                self.stage()
            desktop = json.loads(json.dumps(original))
            desktop["windows_form_bindings"]["workspace"]["responsive_layout"]["guided_pages"] = 10
            put(path, desktop)
            with self.assertRaises(ValueError):
                self.stage()
            for check in gate.PATCH_CHECKS:
                for failure in (False, None):
                    desktop = json.loads(json.dumps(original))
                    item = desktop
                    *sections, name = check.split(".")
                    for section in sections:
                        item = item[section]
                    if failure is None:
                        del item[name]
                    else:
                        item[name] = failure
                    put(path, desktop)
                    with self.subTest(arch=arch, check=check, failure=failure):
                        with self.assertRaisesRegex(ValueError, "win-" + arch + " " + check):
                            self.stage()
            put(path, original)

    def test_progress_and_real_rollback_are_required(self):
        probe = self.incoming / "Interactive-update-evidence-arm64/tested/interactive-arm64.json"
        report = gate.read(probe)
        for change in (dict(visible_progress=[100]), dict(published_upgrade=True), dict(committed=False)):
            put(probe, dict(report, **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()
        put(probe, report)
        trial = self.incoming / "Transition-validation-evidence-x64/candidate-transition.json"
        result = gate.read(trial)
        for change in (dict(plugin_pairing_retained=False), dict(stages=result["stages"][:-1])):
            put(trial, dict(result, **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()

    def test_audit_release_requires_matching_saved_values_and_all_modes(self):
        path = self.release / "universal-acceptance.json"
        report = gate.read(path)
        for changes in (dict(status="partial"), dict(actual={"B5": "2.01", "D6": "1"}),
                        dict(actual={"B5": "2.00"}), dict(actual={}), dict(provider_requests=0),
                        dict(inputs={"template": "f" * 64}), dict(mode="hybrid"), dict(report_sha256=None)):
            item = {**report["cases"][0], **changes}
            put(path, {**report, "cases": [item, *report["cases"][1:]]})
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.stage()
        for change in (dict(sampled_after_capture=False), dict(frozen_commit_required="e" * 40),
                       dict(source_unchanged=False), dict(cases=report["cases"][:-1]),
                       dict(cases=report["cases"] + [report["cases"][0]]), dict(failures=[{}])):
            put(path, {**report, **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()
        put(path, report)
        self.stage()
        for name in ("installed-assessment.json", "universal-acceptance.json",
                     "bounded-workbook-checks.json", "workbook-coverage-smt.json"):
            file = self.release / name
            original = file.read_bytes()
            file.write_bytes(original + b" ")
            with self.subTest(name=name), self.assertRaises(ValueError):
                gate.verify(self.release, self.repo)
            file.write_bytes(original)

    def test_bounded_workbooks_require_unique_cases_and_real_deliveries(self):
        path = self.release / "bounded-workbook-checks.json"
        report = gate.read(path)
        first = report["results"][0]
        for change in (dict(cents=[-1, 0]), dict(cents=[False, -1]), dict(cents=[3, 0]),
                       dict(layout="other"), dict(delivery_sha256=""), dict(requests=0),
                       dict(filled=1), dict(status="partial"), dict(source_sha256="0" * 64)):
            rows = [{**first, **change}, *report["results"][1:]]
            put(path, {**report, "results": rows})
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()
        put(path, report)
        (self.incoming / "Windows-validation-evidence-arm64/managed-runtime-validation.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.stage()

    def test_completion_proof_for_other_code_or_failed_check_cannot_stage(self):
        path = self.release / "workbook-coverage-smt.json"
        report = gate.read(path)
        duplicate = [report["checks"][0]] * len(report["checks"])
        failed = [{**report["checks"][0], "counterexample": "sat"}, *report["checks"][1:]]
        unrelated = [{**item, "obligation": str(n)} for n, item in enumerate(report["checks"])]
        for change in (dict(source_sha256="e" * 64), dict(grid_sha256={}), dict(checks=[]), dict(checks=duplicate),
                       dict(proof_sha256="f" * 64), dict(solver="4.8.0"), dict(checks=unrelated),
                       dict(checks=failed), dict(aggregate_only_mutant=dict(counterexample=[]))):
            put(path, {**report, **change})
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage()
