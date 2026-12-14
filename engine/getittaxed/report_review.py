"""Private report corrections, checked through a fresh ordinary audit.

A changed workbook or a human explanation is a proposal. Only the normal audit
receipts, matching input commitments and explicit review can admit its method.
Report values never become training targets and old reports are never rewritten.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
import json
from pathlib import Path
import shutil
import sqlite3
import threading
import uuid

from .acceptance import compare_workbooks
from .modes.controller import validate_run_mode
from .audit_memory import checked_path, company_identity
from .audit_memory_guidance import correction_guidance
from .audit_memory_patterns import method_from_task
from .contracts import canonical, fingerprint
from .intelligence.store import now
from .workbooks import digest_file


CATEGORIES = {"mapping": "scope_mapping", "calculation": "formula",
              "population": "source_population", "interpretation": "other", "other": "other"}
MAX_REPORT_BYTES = 256 * 1024 * 1024


class ReportReviews:
    def __init__(self, app):
        self.app = app
        self.root = checked_path(app.data_dir / "report-reviews", directory=True, must_exist=False)
        self.root.mkdir(mode=0o700, exist_ok=True)
        self.path = checked_path(self.root / "reviews.sqlite3", must_exist=False)
        self.lock = threading.RLock()
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, namespace TEXT NOT NULL, run_id TEXT NOT NULL, payload TEXT NOT NULL)")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            yield db

    def namespace(self, run_id=None):
        current = self.app.memory._namespace()
        if run_id and self.app.memory._namespace_for_run(run_id) != current:
            raise ValueError("This audit belongs to another organization or user.")
        return canonical(current)

    def get(self, identity):
        with self.db() as db:
            row = db.execute("SELECT payload FROM reviews WHERE id=? AND namespace=?",
                             (str(identity), self.namespace())).fetchone()
        if row is None:
            raise ValueError("The report review is not available in this workspace.")
        return json.loads(row[0])

    def save(self, review):
        review = {**review, "updated_at": now()}
        with self.db() as db:
            db.execute("INSERT INTO reviews VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (review["id"], self.namespace(review["run_id"]), review["run_id"], canonical(review)))
        return review

    def list(self, run_id=None):
        namespace = self.namespace(run_id)
        with self.db() as db:
            rows = db.execute("SELECT payload FROM reviews WHERE namespace=? ORDER BY rowid DESC LIMIT 200", (namespace,)).fetchall()
        reviews = [json.loads(row[0]) for row in rows]
        return {"reviews": [self.public(r) for r in reviews if not run_id or run_id in {r["run_id"], r.get("investigation_run_id")} ]}

    @staticmethod
    def public(review):
        return {**review, "changes": review.get("changes", [])[:50],
                "changes_shown": min(len(review.get("changes", [])), 50)}

    def _branch(self, run_id, report_path):
        self.namespace(run_id)
        record = self.app.record(run_id)
        if run_id in self.app.active:
            raise ValueError("Wait for this audit to stop before reviewing its report.")
        path = checked_path(report_path)
        branch = next((b for b in record.get("completed_branches", [])
                       if b.get("report") and Path(b["report"]).resolve() == path), None)
        if branch is None or str(path) not in [str(Path(p).resolve()) for p in record.get("reports", [])]:
            raise ValueError("Choose a published report from this audit's History page.")
        expected = branch.get("structure", {}).get("sha256")
        if not expected or digest_file(path) != expected:
            raise ValueError("The original published report changed. Restore it and select the edited copy separately.")
        if not company_identity(branch.get("scope", {}).get("company")):
            raise ValueError("A report correction requires a known company scope.")
        directory = self.app._run_path(run_id)
        commitment = json.loads(checked_path(directory / "input-commitment.json").read_text(encoding="utf-8"))
        inventory_path = checked_path(directory / "source-inventory.json")
        if digest_file(inventory_path) != commitment.get("inventory_file_sha256"):
            raise ValueError("The original audit's source commitment changed.")
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        if digest_file(checked_path(record["snapshot_path"])) != commitment.get("template_sha256"):
            raise ValueError("The original audit's template commitment changed.")
        return record, branch, path, commitment, inventory

    def submit(self, run_id, report_path, category, reason, edited_path=None):
        if category not in CATEGORIES or not isinstance(reason, str) or not reason.strip() or len(reason.encode("utf-8")) > 8192:
            raise ValueError("Choose a correction type and briefly explain which method or evidence needs checking.")
        guidance = correction_guidance(reason)
        record, branch, path, commitment, inventory = self._branch(run_id, report_path)
        identity = uuid.uuid4().hex
        review = {"id": identity, "version": 1, "run_id": run_id, "report_path": str(path),
                  "report_sha256": digest_file(path), "scope": branch["scope"], "category": category,
                  "reason": reason, "guidance": guidance, "status": "pending", "created_at": now(),
                  "template_sha256": commitment["template_sha256"], "source_sha256": inventory["sha256"],
                  "changes": [], "change_count": 0, "financial_correctness_claim": False}
        staged = None
        try:
            if edited_path:
                candidate = checked_path(edited_path)
                if candidate == path or candidate.suffix.lower() not in {".xlsx", ".xlsm", ".xltx"}:
                    raise ValueError("Select a separate edited Excel report; keep the original report unchanged.")
                if candidate.stat().st_size > MAX_REPORT_BYTES:
                    raise ValueError("This report exceeds the 256 MiB review limit.")
                before = digest_file(candidate)
                directory = self.root / identity
                directory.mkdir(mode=0o700)
                staged = directory / ("proposal" + candidate.suffix.lower())
                with candidate.open("rb") as source, staged.open("xb") as target:
                    shutil.copyfileobj(source, target, 1024 * 1024)
                if staged.stat().st_size > MAX_REPORT_BYTES or digest_file(staged) != before or digest_file(candidate) != before:
                    raise ValueError("The edited report changed while its review copy was being captured.")
                differences = compare_workbooks(path, staged, actual_scope=branch["scope"], expected_scope=branch["scope"],
                                                baseline_confirmed=False, execution_status=record["status"])
                review.update(edited_path=str(staged), edited_sha256=before,
                              changes=differences["differences"], change_count=differences["mismatch_count"])
            with self.lock:
                review = self.save(review)
            return {"review": self.public(review), "summary": "Saved a proposed correction. Its numbers are not learned. Investigate it against the current template and source evidence."}
        except BaseException:
            if staged is not None:
                staged.unlink(missing_ok=True)
                staged.parent.rmdir()
            raise

    def investigate(self, identity):
        with self.lock:
            review = self.get(identity)
            if review["status"] not in {"pending", "investigating", "verification_failed"}:
                raise ValueError("Only a pending correction can start an investigation.")
            previous_run = review.get("investigation_run_id")
            if previous_run and previous_run in self.app.active:
                return {"run_id": previous_run, "review_id": identity, "summary": "This correction already has an active investigation."}
            record, branch, _, commitment, inventory = self._branch(review["run_id"], review["report_path"])
            if commitment["template_sha256"] != review["template_sha256"] or inventory["sha256"] != review["source_sha256"]:
                raise ValueError("The reviewed input commitments changed. Submit a new review from the current audit.")
            context = {"version": 1, "review_id": identity, "scope": review["scope"],
                       "template_sha256": review["template_sha256"], "source_sha256": review["source_sha256"],
                       "guidance": review["guidance"], "category": review["category"],
                       "policy": "Unverified user-proposed method to investigate. Re-read current requirements and all relevant source evidence. Do not copy previous answers or treat this explanation as a template requirement."}
            response = self.app.start({"template_path": record["template_path"], "source_path": record["source_path"],
                                       "output_dir": str(Path(record["output_dir"]).parent),
                                       "execution_mode": validate_run_mode(record)}, review_context=context)
            review.update(status="investigating", investigation_run_id=response["run_id"])
            self.save(review)
            return {**response, "review_id": identity,
                    "summary": "Started a new checked audit for this proposed method. The original report and its attempt history are retained."}

    def approve(self, identity, *, verified_run_id=None, report_path=None, confirmed=False):
        if confirmed is not True:
            raise ValueError("Explicitly confirm that you reviewed the corrected method and its evidence.")
        with self.lock:
            review = self.get(identity)
            if review["status"] == "approved":
                return {"review": self.public(review), "summary": "This verified correction is already approved."}
            if review["status"] == "rejected":
                raise ValueError("A rejected correction cannot be approved.")
            run_id = verified_run_id or review.get("investigation_run_id")
            if not run_id or run_id == review["run_id"]:
                raise ValueError("Choose the separate verified investigation for this correction.")
            self.namespace(run_id)
            record = self.app.record(run_id)
            context = record.get("review_context", {})
            if context.get("review_id") != identity or run_id != review.get("investigation_run_id"):
                raise ValueError("The selected audit is not this correction's investigation.")
            if record.get("status") != "verified" or run_id in self.app.active:
                raise ValueError("Finish independent audit verification before approving this correction.")
            directory = self.app._run_path(run_id)
            validated = self.app.memory._validated_run(directory, record)
            if validated is None:
                raise ValueError("Demonstrations cannot establish financial correction learning.")
            _, _, template, inventory, _, branches, hashes = validated
            commitment = json.loads((directory / "input-commitment.json").read_text(encoding="utf-8"))
            if commitment.get("review_context_sha256") != fingerprint(context):
                raise ValueError("The proposed review context changed after the audit was captured.")
            if template["sha256"] != review["template_sha256"] or inventory["sha256"] != review["source_sha256"]:
                raise ValueError("This correction was investigated with different inputs. Create a new review for those inputs.")
            matching = [b for b in branches if b[0] == review["scope"] and (not report_path or b[3] == Path(report_path).resolve())]
            if len(matching) != 1:
                raise ValueError("Choose the verified report for the reviewed company, branch and period.")
            scope, tasks, _, report, _ = matching[0]
            comparison = None
            if review.get("edited_path"):
                edited = checked_path(review["edited_path"])
                if digest_file(edited) != review["edited_sha256"]:
                    raise ValueError("The captured correction proposal changed.")
                comparison = compare_workbooks(report, edited, actual_scope=scope, expected_scope=review["scope"],
                                                baseline_confirmed=True, execution_status="verified")
                if not comparison["accepted"]:
                    review.update(status="verification_failed", comparison=comparison)
                    self.save(review)
                    return {"review": self.public(review), "summary": "The independently generated report does not match the reviewed proposal. No correction was learned."}
            # Revoke the old run's dependent methods before admitting the checked
            # successor. The new method is tied to actual verified task receipts.
            memory = self.app.memory
            namespace = memory._namespace()
            with memory._db() as db:
                old = [r[0] for r in db.execute("SELECT id FROM memory_entries WHERE origin=? AND company_key=? AND state='active' AND " + memory._owned_sql(),
                                                ("run:" + review["run_id"], company_identity(scope["company"]), *namespace))]
            for old_id in old:
                if memory.get(old_id)["state"] == "active":
                    memory.invalidate(old_id, "A separately verified report correction superseded this audit method.")
            learned = memory.learn_run(directory, record, user_approved=True)
            provenance = {"run_id": run_id, "template_sha256": template["sha256"],
                          "source_sha256": inventory["sha256"], **hashes}
            identities = []
            with memory._db(write=True) as db:
                for task in tasks:
                    method = method_from_task(task)
                    if method is None:
                        continue
                    payload = {"pattern": {"schema": 1, "category": CATEGORIES[review["category"]],
                                           "method": method, "fresh_binding_required": True},
                               "basis": "verified_repair", "guidance": review["guidance"]}
                    identities.append(memory._insert(db, "corrective", scope["company"], payload, provenance,
                                      trust="engine_verified", origin="report-review:" + identity,
                                      title="Reviewed method from independently verified audit",
                                      unique_key="report-review:" + identity + ":" + fingerprint(method), namespace=namespace))
            memory._approved_learning(identities, namespace=namespace)
            review.update(status="approved", verified_run_id=run_id, verified_report=str(report),
                          method_entry_ids=identities, learning=learned,
                          verification={"input_commitments_match": True, "independent_audit_receipts": True,
                                        "explicit_method_review": True, "edited_report_match": comparison["accepted"] if comparison else None},
                          financial_correctness_claim="bounded_verified_audit_and_explicit_review")
            self.save(review)
            return {"review": self.public(review), "summary": "Approved the checked correction. Answer-free methods can now help future audits; current evidence and all financial checks still apply."}

    def reject(self, identity, reason=""):
        if not isinstance(reason, str) or len(reason) > 4000:
            raise ValueError("Keep the review explanation brief.")
        with self.lock:
            review = self.get(identity)
            if review["status"] == "approved":
                # This investigation's ordinary learning was admitted only by
                # this approval too. Withdrawing it must revoke both routes.
                for entry in set(review.get("method_entry_ids", [])) | set(review.get("learning", {}).get("entry_ids", [])):
                    self.app.memory.invalidate(entry, "User withdrew the correction approval.")
            review.update(status="rejected", rejection_reason=reason)
            self.save(review)
        return {"review": self.public(review), "summary": "Rejected the correction; its method will not be used as approved correction knowledge."}

    def dispatch(self, method, params):
        allowed = {"corrections.submit": {"run_id", "report_path", "category", "reason", "edited_path"},
                   "corrections.list": {"run_id"}, "corrections.get": {"id"}, "corrections.investigate": {"id"},
                   "corrections.approve": {"id", "verified_run_id", "report_path", "confirmed"},
                   "corrections.reject": {"id", "reason"}}
        if method not in allowed or not isinstance(params, dict) or set(params) - allowed[method]:
            raise ValueError("Unknown report correction request.")
        if method == "corrections.submit":
            return self.submit(**params)
        if method == "corrections.list":
            return self.list(params.get("run_id"))
        if method == "corrections.get":
            return {"review": self.public(self.get(params["id"]))}
        if method == "corrections.investigate":
            return self.investigate(params["id"])
        if method == "corrections.approve":
            return self.approve(params["id"], **{k: v for k, v in params.items() if k != "id"})
        return self.reject(params["id"], params.get("reason", ""))
