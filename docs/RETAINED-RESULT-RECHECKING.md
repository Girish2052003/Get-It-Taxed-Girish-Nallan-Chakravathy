# Rechecking retained financial results

An earlier accepted receipt records what an earlier invocation established. An
explicit resume now checks that receipt with the current verifier before it can
supply an upstream value or a current saved report. A fully completed run uses
the same admission path. Merely opening history remains read-only.

## Task admission

The scheduler initially treats old verified receipts as candidates. It checks
them inside bounded spawned workers, in dependency order. A dependent receipt
cannot supply values until its original and retained effective dependencies
have passed current checks.

Successful admission performs no task execution, model request, new attempt
claim or new publication repair. It preserves the receipt's actual original
attempt number, including a result accepted on the fourth execution. The
original execution plus at most three repairs remains the durable limit.

A completed negative check withdraws the task's current acceptance and keeps
its earlier receipt history. Descendants are withheld until their dependencies
are again admissible; they are not falsely reported as independently rejected.
There is no automatic new repair during that admission invocation.

A timeout, cancellation, crashed worker, malformed verification response or
temporarily unavailable source/approval database means the check did not
finish. The task is withheld from this invocation, but its durable accepted
history and remaining attempt budget stay intact for retry. An authenticated,
readable approval store that lacks the required digest is a different case:
that is a completed negative check.

Retained model-reviewed repairs use their recorded role identifiers solely to
reconstruct the original approval binding. The worker still checks the exact
current-input receipt and stored approval digest. It does not call a model,
rewrite current settings, or manufacture a new approval.

## Report presentation

Windows and Linux interfaces expose rechecking for completed audits. On an
explicit recheck, earlier report paths move out of the current output list and
into `historical_reports`. Withdrawing current acceptance leaves the original
workbooks, accountability files, publication manifest and financial receipts
unchanged. Successful readmission can refresh current status, summary and
accountability metadata; it does not rewrite an unchanged completed workbook or
consume another publication attempt.

`Report status.json` and `Audit Summary.html` state that these older files are
historical until current verification readmits them. A history-only summary
labels the untouched manifest as the previous publication and does not present
its old numerical coverage as a current result.

This status update also covers input-commitment failures, malformed JSON,
unavailable retained inputs, exhausted deadlines and invocation launch errors.
Status notification and desktop error-path refresh keep the displayed current
report list aligned with the durable record after a rejected request.
A failed supervisor thread start releases only its unstarted registered owner,
preserves the original error as a processing failure, and leaves a later retry
available.

Output status writes run in a separate process with a five-second bound. They
require an existing absolute output directory, reject redirected directories
and protected input paths, and recheck directory identity before atomic writes.
An initial folder alias is retained as its admitted canonical directory when
publication begins. Older retained aliases must resolve to the original report
parent; the selected directory and canonical directory identities are checked
again before writes. The notice never creates an output directory or opens an
earlier report file. If the
notice cannot be written, the run still withholds current links and records an
explicit `report_status_unavailable` issue. A later recheck can retry the notice.

## Compatibility and evidence

Current admission does not silently reindex a source population that omitted
inferred records. Such a run remains historical; a fresh audit from current
original inputs is required. Existing task counts and model charges are not
reset. Named-record formats and native declared Tables are assessed against
their actual population contract rather than rejected solely by version.

The Python regressions exercise saved Application workbooks, real scheduler
processes, source and approval failures, original fourth-attempt receipts,
dependent tasks, completed-run rechecks and current/historical output notices.
The desktop installation probes additionally reject a genuine synthetic
recheck through the RPC error path, inspect the displayed report lists, restore
the unchanged original fixture inventory and readmit the same workbook bytes.
Native probe success must be established by the workflow for the final source.

Independent worker completion order does not change a publication: final
accountability uses the retained plan's task order while preserving each task's
own cell and row sequence. An older publication may have committed a different
completion order. Its file must still match its original byte hash; the complete
saved-workbook checker must then prove that its values, formulas, notes, links,
formats and preserved template parts satisfy the current request before the
original publication can be reused. That compatibility check does not rewrite
the old receipt or reset its counter. A genuinely revised partial report still
uses the original publication limit. Temporarily unavailable inputs leave the
existing publication available for a later check.

These are implementation and persistence checks. They do not prove that a live
model correctly understood an arbitrary audit or that an actual client report
has professional financial acceptance.
