"""Reconcile same-run Windows trials after verify_platform_suites.compare_suites.

The Windows suite binds the raw Git checkout including CRLF. Failed trials
are observations, never evidence of a successful control operation. No models
or OCR tools are started while reviewing these synthetic receipts.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
import re

from engine.tests.test_paired_ocr import AMOUNT, HEIGHT, WIDTH, scan
from getittaxed import __version__
from scripts import verify_paired_financial_windows as financial
from scripts import verify_paired_ocr as ocr
from scripts.financial_local_model import LIMITS, STOCK_CSV
from scripts.source_identity import ROOT


OCR_TEST = "engine/tests/test_paired_ocr.py"
OCR = {"workspace.ocr.inspect", "workspace.ocr.confirm"}


def _require(condition, label):
    if not condition:
        raise ValueError("Invalid paired trial evidence: " + label)


def _fields(row, **values):
    for key, value in values.items():
        _require(type(row.get(key)) is type(value) and row[key] == value, key)


def _digest(value):
    _require(isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value), "SHA-256")
    return value


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _identity(receipt, source, sha, platform):
    # compare_suites already compared the normalized checkout and test inventory.
    # The model builder uses the raw Windows bytes, not the Linux bundle hash.
    _fields(source, git_head=sha)
    _fields(receipt["measured_architecture"], native_platform=platform, process_platform=platform,
            emulated=False)
    windows = receipt["source"]
    _fields(windows, git_head=sha)
    for identity in (source, windows):
        files = identity["files_sha256"]
        _require(files.keys() == source["files_sha256"].keys(), "different checkout inputs")
        encoded = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        _fields(identity, bundle_sha256=_sha(encoded))
    payload = (ROOT / OCR_TEST).read_bytes()
    _require(_sha(payload) == source["files_sha256"][OCR_TEST], "different OCR test")
    lf = payload.replace(b"\r\n", b"\n")
    test_hash = windows["files_sha256"][OCR_TEST]
    _require(test_hash in {_sha(lf), _sha(lf.replace(b"\n", b"\r\n"))}, "different Windows OCR test")
    return windows["bundle_sha256"], test_hash


def _png(row, sha, run, platform, arch, test_hash):
    _fields(row, schema=1, version=__version__, run=run, platform=platform, native_arch=arch,
            process_arch=arch, emulated=False, customer_data_used=False, financial_acceptance=False,
            chatgpt_ui_tested=False, kind="Control.call with local system Tesseract and a known synthetic amount")
    _fields(row["code_identity"], git_head=sha, test_sha256=test_hash)
    if row["passed"] is False:
        timeout = row.get("error_type") in {"TimeoutExpired", "TimeoutError"}
        return dict(passed=False, timed_out=timeout, reason="timeout" if timeout else "unverified")
    _fields(row, passed=True, stage="complete", temporary_backend_removed=True, corrections=0,
            document_type="single synthetic PNG", expected_text=AMOUNT, pdf_tested=False,
            source_sha256=_sha(scan()), denied=["unconfirmed", "stale_review"])
    backend, tool = row["backend"], row["executable"]
    _fields(backend, commit=ocr.PORTS, version=ocr.OCR_VERSION, language_url=ocr.LANGUAGE_URL,
            language_sha256=ocr.LANGUAGE_SHA256, ports_repository="https://github.com/microsoft/vcpkg")
    _digest(backend["port_sha256"])
    _fields(tool, format="PE", architecture=arch, sha256=_digest(backend["files"]["tesseract.exe"]))
    _require(re.match(r"^tesseract\s+v?" + re.escape(ocr.OCR_VERSION) + r"\b", tool["version"], re.I),
             "wrong Tesseract version")
    checks = row["verified"]
    _require(set(checks) == OCR, "missing OCR action")
    preview, confirmed = checks["workspace.ocr.inspect"], checks["workspace.ocr.confirm"]
    _fields(preview, review_required=True, engines={"tesseract": tool["sha256"]},
            rasters=[dict(page=1, width=WIDTH, height=HEIGHT, sha256=row["source_sha256"])])
    word = preview["recognized"]
    _fields(word, amount=True, review_required=True, page=1, text=AMOUNT)
    _require(0 <= Decimal(word["confidence"]) <= 100
             and 0 <= word["left"] < word["left"] + word["width"] <= WIDTH
             and 0 <= word["top"] < word["top"] + word["height"] <= HEIGHT, "OCR measurement")
    _fields(confirmed, rows=1, input_unchanged=True, reviewed_amount=AMOUNT)
    _digest(preview["review_sha256"])
    _digest(confirmed["confirmation_sha256"])
    _digest(confirmed["export_sha256"])
    return dict(passed=True, timed_out=False, reason="verified", pdf_tested=False, rows=1,
                source_sha256=row["source_sha256"], export_sha256=confirmed["export_sha256"])


def _branches(check):
    _fields(check, passed=True, stock_csv_sha256=STOCK_CSV)
    totals = {"East": Decimal("300.30"), "West": Decimal("550.55")}
    reports = set()
    for branch in check["branches"]:
        total = totals.pop(branch["branch"])
        _fields(branch, passed=True)
        _fields(branch["checks"], count_total_mean=True, formula_preserved=True, ledger=True,
                observation_present=True, population=True, scope=True)
        _require(total == Decimal(branch["expected_total"]) == Decimal(branch["observed_total"]),
                 "stock sample totals")
        _digest(branch["accountability_sha256"])
        reports.add(_digest(branch["report_sha256"]))
    _require(not totals and len(reports) == 2, "distinct stock reports")


def _model(row, sha, run, platform, arch, bundle):
    _fields(row, schema=1, commit=sha, run=run, platform=platform, source_bundle_sha256=bundle,
            kind="optional_paired_native_windows_financial_qwen3_4b", controller_execution_mode="native",
            entry_point="Control.call", operation=financial.SAMPLE, synthetic_only=True, chatgpt_ui_tested=False,
            desktop_transport_tested=False, product_defaults_changed=False, customer_financial_acceptance=False,
            remote_ai_allowed=False, authored_audit_plan_used=False, model=financial.PIN,
            inference_settings=financial.INFERENCE)
    _fields(row["host"], native_platform=platform, process_platform=platform, process_bitness=64,
            native_arch=arch, process_arch=arch, system="Windows", emulated=False)
    _require(row["limits"] in (LIMITS, financial.LIMITS), "unrecognized model limits")
    budget = row["limits"]["run_timeout_seconds"]
    paired = row["paired_control"]
    _fields(paired, passed=row["passed"])
    sample, audit = paired.get("sample", {}), row.get("audit", {})
    if sample:
        _fields(sample, budget_seconds=budget)
    if audit:
        _fields(audit, engine_version=__version__)
    issues = audit.get("issue_categories", sample.get("issues", {}))
    timeout = bool(issues.get("timeout") or sample.get("supervisor_timeout")
                   or row.get("error_type") in {"TimeoutExpired", "TimeoutError"})
    result = dict(passed=False, budget_seconds=budget, timed_out=timeout,
                  reason="timeout" if timeout else "unverified")
    if row["passed"] is False:
        return result
    _fields(row, passed=True, phase="evaluated", isolated_runtime_removed=True, owned_runtime_stopped=True,
            bound_profile=True)
    _require(not timeout and financial.claim_supported(row), "unsupported model acceptance")
    _fields(paired, stage="complete", inference_responses=len(audit["responses"]))
    _require(paired["calls"].count(financial.SAMPLE) == 1, "duplicate model sample")
    verified = paired["verified"]
    _fields(verified["models.local.stop"], port_closed=True)
    _fields(row["runtime"], platform=platform, origin="official Ollama release", publisher_checksum_supplied=True)
    _digest(row["runtime"]["archive_sha256"])
    _fields(verified, **{financial.INSTALL: row["runtime"], "models.local.start": row["server"]})
    for process in [row["server"], *row["native_runners"]]:
        _fields(process, native_arch=arch, process_arch=arch, emulated=False)
        _digest(process["executable_sha256"])
    manifest = _digest(row["manifest_digest"])
    _fields(verified["models.local.import"], blob_sha256=financial.PIN["sha256"], model_digest=manifest)
    _fields(verified["models.local.use"], managed_keyless_loopback=True, model=financial.MODEL)
    _fields(row["loaded_model"], name=financial.MODEL, digest=manifest)
    _fields(audit["summary"], branches=2, verified_cells=20, required_cells=20, unresolved_cells=0)
    _fields(audit, status="verified", issue_categories={})
    elapsed = audit["elapsed_seconds"]
    _require(type(elapsed) in (float, int) and math.isfinite(elapsed) and 0 < elapsed <= budget,
             "elapsed sample budget")
    roles = sorted({item["role"] for item in audit["responses"] if item["completion_state"] == "complete"
                    and item["usage"].get("output_tokens", 0) > 0})
    outcome = dict(mode="agentic", status="verified", reports=2, verified_cells=20, completed_roles=roles)
    _fields(sample, **outcome, passed=True, profile_match=True, observed_responses=len(audit["responses"]),
            elapsed_seconds=elapsed, issues={}, independent_check=audit["independent_check"])
    _fields(verified[financial.SAMPLE], **outcome)
    _branches(audit["independent_check"])
    return {**result, **outcome, "passed": True, "reason": "verified", "elapsed_seconds": elapsed}


def supplemental(read, sha, run, platform, source):
    """Return additional independently checked names and bounded, non-private observations."""
    _require(platform in ("win-x64", "win-arm64") and re.fullmatch("[a-f0-9]{40}", sha)
             and re.fullmatch("[1-9][0-9]*", run), "source, run or platform")
    arch = platform.removeprefix("win-")
    suite = read("Windows-regression-log-" + arch, "platform-tests.json")
    raster = read("Paired-OCR-" + platform, "paired-ocr.json")
    model = read("Paired-financial-qwen3-4b-" + arch, "paired-financial-qwen3-4b-" + arch + ".json")
    try:
        bundle, test_hash = _identity(suite, source, sha, platform)
        png = _png(raster, sha, run, platform, arch, test_hash)
        qwen = _model(model, sha, run, platform, arch, bundle)
    except (AttributeError, KeyError, TypeError, InvalidOperation, OverflowError) as error:
        raise ValueError("Malformed paired Windows trial evidence") from error
    checked = OCR.copy() if png["passed"] else set()
    if qwen["passed"]:
        checked.add(financial.SAMPLE)
    return checked, {"png_ocr": png, "qwen3_4b": qwen, "chatgpt_ui_tested": False, "synthetic_only": True}
