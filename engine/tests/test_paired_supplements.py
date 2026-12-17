"""Contract tests with in-memory receipts. No installed backend or network access."""
import copy
import json
import unittest

from scripts import paired_supplements as gate


SHA, RUN = "a" * 40, "1234"
MODEL = gate.financial


def source(payload):
    files = {gate.OCR_TEST: gate._sha(payload)}
    digest = gate._sha(json.dumps(files, sort_keys=True, separators=(",", ":")).encode())
    return dict(git_head=SHA, files_sha256=files, bundle_sha256=digest)


def png(platform, arch, test_hash):
    image = gate._sha(gate.scan())
    engine = "e" * 64
    inspect = dict(review_sha256="b" * 64, review_required=True, engines={"tesseract": engine},
                   rasters=[dict(page=1, width=gate.WIDTH, height=gate.HEIGHT, sha256=image)],
                   recognized=dict(text=gate.AMOUNT, review_required=True, amount=True, confidence="97.4",
                                   left=2, top=5, width=150, height=50, page=1))
    confirm = dict(confirmation_sha256="c" * 64, export_sha256="d" * 64, input_unchanged=True,
                   rows=1, reviewed_amount=gate.AMOUNT)
    backend = dict(commit=gate.ocr.PORTS, version=gate.ocr.OCR_VERSION, language_url=gate.ocr.LANGUAGE_URL,
                   language_sha256=gate.ocr.LANGUAGE_SHA256, ports_repository="https://github.com/microsoft/vcpkg",
                   files={"tesseract.exe": engine}, port_sha256="a" * 64)
    return dict(schema=1, version=gate.__version__, run=RUN, platform=platform, native_arch=arch, process_arch=arch,
                emulated=False, customer_data_used=False, financial_acceptance=False, chatgpt_ui_tested=False,
                kind="Control.call with local system Tesseract and a known synthetic amount",
                code_identity=dict(git_head=SHA, test_sha256=test_hash), passed=True, stage="complete",
                temporary_backend_removed=True, corrections=0, document_type="single synthetic PNG",
                expected_text=gate.AMOUNT, pdf_tested=False, source_sha256=image, denied=["unconfirmed", "stale_review"],
                backend=backend, executable=dict(format="PE", architecture=arch, sha256=engine,
                                                 version="tesseract " + gate.ocr.OCR_VERSION),
                verified={"workspace.ocr.inspect": inspect, "workspace.ocr.confirm": confirm})


def model(host, bundle, budget):
    platform = host["native_platform"]
    checks = dict(count_total_mean=True, formula_preserved=True, ledger=True, observation_present=True,
                  population=True, scope=True)
    branches = [dict(passed=True, branch=branch, expected_total=total, observed_total=total,
                     checks=checks.copy(), report_sha256=key * 64, accountability_sha256=key * 64)
                for branch, total, key in (("East", "300.30", "1"), ("West", "550.55", "2"))]
    independent = dict(passed=True, stock_csv_sha256=gate.STOCK_CSV, branches=branches)
    roles = ["planner", "verifier"]
    audit = dict(status="verified", engine_version=gate.__version__, issue_categories={}, elapsed_seconds=1200.0,
                 independent_check=independent, summary=dict(branches=2, verified_cells=20, required_cells=20,
                 unresolved_cells=0), responses=[dict(role=role, protocol="ollama", completion_state="complete",
                 usage=dict(output_tokens=12)) for role in roles], audit_budget=dict(max_calls=24, max_tokens=1000000,
                 calls=2, reserved_tokens=1000), planning_attempts=[
                     dict(phase=phase + ":page:1", accepted=True, in_flight=False, attempts=1)
                     for phase in ("inventory", "inventory:blind", "plan")])
    runtime = dict(platform=platform, origin="official Ollama release", publisher_checksum_supplied=True,
                   archive_sha256="a" * 64)
    process = dict(native_arch=host["native_arch"], process_arch=host["process_arch"], emulated=False,
                   executable_sha256="a" * 64)
    outcome = dict(status="verified", mode="agentic", reports=2, verified_cells=20, completed_roles=roles)
    sample = dict(**outcome, passed=True, budget_seconds=budget, observed_responses=2, profile_match=True,
                  issues={}, elapsed_seconds=1200.0, independent_check=copy.deepcopy(independent))
    model_digest = "f" * 64
    verified = {MODEL.SAMPLE: outcome, MODEL.INSTALL: runtime, "models.local.start": process,
                "models.local.import": dict(blob_sha256=MODEL.PIN["sha256"], model_digest=model_digest),
                "models.local.use": dict(managed_keyless_loopback=True, model=MODEL.MODEL),
                "models.local.stop": dict(port_closed=True)}
    paired = dict(calls=sorted(MODEL.REQUIRED), completed=sorted(MODEL.REQUIRED), stage="complete", passed=True,
                  sample=sample, inference_responses=2, verified=verified)
    return dict(schema=1, commit=SHA, run=RUN, platform=platform, source_bundle_sha256=bundle,
                kind="optional_paired_native_windows_financial_qwen3_4b", controller_execution_mode="native",
                entry_point="Control.call", operation=MODEL.SAMPLE, synthetic_only=True, chatgpt_ui_tested=False,
                desktop_transport_tested=False, product_defaults_changed=False, customer_financial_acceptance=False,
                remote_ai_allowed=False, authored_audit_plan_used=False, model=MODEL.PIN, inference_settings=MODEL.INFERENCE,
                host=host.copy(), runtime=runtime, native_runners=[process.copy()], server=process, phase="evaluated",
                passed=True, isolated_runtime_removed=True, owned_runtime_stopped=True, bound_profile=True,
                loaded_model=dict(name=MODEL.MODEL, digest=model_digest), manifest_digest=model_digest,
                audit=audit, paired_control=paired, limits={**gate.LIMITS, "run_timeout_seconds": budget})


class SupplementTests(unittest.TestCase):
    def fixtures(self, arch="arm64", budget=7200):
        test = (gate.ROOT / gate.OCR_TEST).read_bytes()
        self.source = source(test)
        windows = source(test.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.platform = "win-" + arch
        host = dict(native_platform=self.platform, process_platform=self.platform, native_arch=arch,
                    process_arch=arch, system="Windows", process_bitness=64, emulated=False)
        self.png = png(self.platform, arch, windows["files_sha256"][gate.OCR_TEST])
        self.model = model(host, windows["bundle_sha256"], budget)
        self.inputs = {
            ("Windows-regression-log-" + arch, "platform-tests.json"): dict(measured_architecture=host, source=windows),
            ("Paired-OCR-" + self.platform, "paired-ocr.json"): self.png,
            ("Paired-financial-qwen3-4b-" + arch, "paired-financial-qwen3-4b-" + arch + ".json"): self.model,
        }

    def review(self):
        return gate.supplemental(lambda folder, name: self.inputs[folder, name], SHA, RUN, self.platform, self.source)

    def test_exact_actions_for_new_and_previous_sample_budgets(self):
        for arch, budget in (("arm64", 7200), ("x64", 1500)):
            self.fixtures(arch, budget)
            checked, summary = self.review()
            self.assertEqual(checked, {"workspace.ocr.confirm", "workspace.ocr.inspect", "models.acceptance.start"})
            self.assertEqual(summary["qwen3_4b"]["budget_seconds"], budget)
            self.assertFalse(summary["png_ocr"]["pdf_tested"] or summary["chatgpt_ui_tested"])

    def test_arm_timeout_is_visible_without_requiring_reports_or_credit(self):
        self.fixtures(budget=1500)
        self.model.update(passed=False, audit=dict(engine_version=gate.__version__, issue_categories={"timeout": 1}),
                          paired_control=dict(passed=False, sample=dict(budget_seconds=1500, passed=False)))
        checked, evidence = self.review()
        self.assertEqual(checked, gate.OCR)
        self.assertTrue(evidence["qwen3_4b"]["timed_out"])
        self.assertFalse(evidence["qwen3_4b"]["passed"])
        self.model["commit"] = "b" * 40
        with self.assertRaises(ValueError):
            self.review()

    def test_failed_ocr_does_not_cancel_financial_evidence(self):
        self.fixtures()
        self.png.update(passed=False, stage="native_build", verified={})
        checked, evidence = self.review()
        self.assertEqual(checked, {MODEL.SAMPLE})
        self.assertEqual(evidence["png_ocr"]["reason"], "unverified")

    def test_foreign_or_missing_identity_and_mixed_architectures_rejected(self):
        for key in ("run", "source_bundle_sha256", "platform", "test_sha256", "native_arch", "ocr_run"):
            self.fixtures()
            if key == "test_sha256":
                self.png["code_identity"][key] = "d" * 64
            elif key == "ocr_run":
                self.png.pop("run")
            elif key == "native_arch":
                self.model["native_runners"][0][key] = "x64"
            else:
                self.model[key] = "f" * 64
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review()

    def test_reject_false_ocr_claims(self):
        for key in ("amount", "review", "stale", "backend", "changed"):
            self.fixtures()
            inspect = self.png["verified"]["workspace.ocr.inspect"]
            if key == "amount":
                inspect["recognized"]["text"] = "999"
            elif key == "review":
                inspect["recognized"]["review_required"] = False
            elif key == "stale":
                self.png["denied"].pop()
            elif key == "backend":
                self.png["backend"]["files"]["tesseract.exe"] = "3" * 64
            else:
                self.png["verified"]["workspace.ocr.confirm"]["input_unchanged"] = False
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review()

    def test_reject_false_model_claims_even_when_both_oracles_agree(self):
        for key in ("total", "duplicate", "formula", "no_verifier", "budget", "missing_report", "stale"):
            self.fixtures()
            trial = self.model["paired_control"]
            audit = self.model["audit"]
            branches = audit["independent_check"]["branches"]
            if key == "total":
                branches[0].update(expected_total="500", observed_total="500")
            elif key == "duplicate":
                branches[1]["report_sha256"] = branches[0]["report_sha256"]
            elif key == "formula":
                branches[0]["checks"]["formula_preserved"] = False
            elif key == "no_verifier":
                audit["responses"][1]["completion_state"] = "incomplete"
            elif key == "budget":
                trial["sample"]["budget_seconds"] = 1500
            elif key == "missing_report":
                branches.pop()
            else:
                trial["verified"]["models.local.import"]["model_digest"] = "6" * 64
            trial["sample"]["independent_check"] = copy.deepcopy(audit["independent_check"])
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.review()
