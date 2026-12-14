# Master acceptance and evidence

[The machine-readable crosswalk](v07-traceability.json) records all 540 expected
invariants and identifies the related implementation files and individual test
methods. The statement of each obligation is its expected invariant. Each of the
145 earlier ALIA and mode IDs has a link to a related master obligation. Its
original behavior, release checks and evidence obligations remain in the
[existing register](v06-traceability.json). The original requirements, native
release workflow and subsequent upgrades must still pass their own gates.

## Check the crosswalk

Run these commands from the repository root in the development environment.

```bash
python scripts/verify_v07_requirements.py --inventory-only --output artifacts/v07-inventory.json
python scripts/run_engine_checks.py --output artifacts/engine-tests.json
python scripts/verify_v07_requirements.py --suite artifacts/engine-tests.json --output artifacts/v07-requirements.json
```

Reuse the full engine receipt when the source bytes and commit still match.
The inventory command validates IDs, expected statements, retained gates, file
paths and exact method declarations. It gives no passing results. The engine
command executes the complete discovered suite. The final command verifies the
actual test population and its outcomes against a fresh discovery, source commit
and input hashes. Run that command with the same dependencies as the suite.
It records the input receipt commitment, code and fixture hashes, test IDs,
results, nonpassing tests, remaining gaps, and prior validation obligations.
For linked test methods the path is `engine/tests/<module>.py`, where the
module is the part before the first dot.

| Coverage | Interpretation |
| --- | --- |
| direct | Only passing assertions for all named methods can earn a pass within those specific scenarios. |
| partial | Related checks cover part of the obligation. See the outstanding work for the missing challenge. |
| external | Independent evidence is required, such as a native run, live provider, separately authored challenge or matching private audit. |
| gap | A capability is missing. References identify adjacent code and boundary tests for the repair. |

A failed linked execution takes precedence, including an unexpected success.
Skipped or expected-failure tests cannot supply a passing assertion. A complete
receipt with pending requirements can produce a valid diagnostic report.
Use `--require-complete` with the final command to return a nonzero exit code
for outstanding requirements or any nonpassing tests. This report does not
grant permission to publish. The independent prior gates and expanded acceptance
criteria must also be satisfied. Keep any private baseline, client workbooks
and provider credentials outside the public repository.

The [supplemental register](v07-additions.json) covers the 135 additional claims and the first 50 settings categories. Its separately checked identity is `ADDITIONS_IDENTITY`. Both registers are required by the same strict command. See the [amendments](v07-amendments.md) for mode, calendar and native interaction evidence.

The register commitment covers wording, scope, paths and all links. When a
capability changes, add a positive and a negative regression, inspect the
evidence and review the exact register diff. Recompute the commitment using
`identity(load(REGISTER))` in the verification module and update
`REGISTER_IDENTITY` as part of the reviewed change. A changed source bundle
requires new evidence. Report synthetic and professional outcomes separately.

## Review selected input decisions

* When a report has introductory rows, inspect the detected headings, physical
  detail range, footer formulas and unbound columns. The analytics reader
  recognizes a single contiguous body under merged banners with a final total.
  At least one uniquely named numeric column must have complete source values
  and a matching full-body SUM range. The reader recalculates from detail
  rows. Cached totals have no authority over the result. Unresolved cells,
  conflicting ranges and unsupported layouts still require review. Analyze one
  such report at a time. Combining reports with unverified company or currency
  scope, or accepting embedded subtotal lines, can double count amounts.
* To count selected physical records, choose **Count data rows**. This mode
  keeps duplicates. A transaction ID count can give a different result.
  The forecast checks lineage for this built-in measure before enforcing
  nonnegative support. A positive history alone cannot justify clipping
  a signed measure. See the [forecast guide](ufe-acceptance.md) for the
  evaluation and uncertainty limits.
* For local analytics change scores, inspect the diagnostic model entries.
  They identify the adapter, implementation version, numeric controls it
  consulted, ordered input digest and successful score digest. Recompute
  using the same ordered observations and controls. A matching receipt hash
  checks consistency only. It supplies neither a signature nor causation.
  The checks in `test_analytics_diagnostics.py` cover EWMA, CUSUM and
  isolation forest. Other algorithm families require separate evidence.
* The workbook evaluator accepts direct Boolean and canonical unsigned integer
  text literals in selected Excel arithmetic and COUNT expressions. It retains
  referenced text identifiers as text. Use `test_universal_audit_literals.py`
  for saved-formula verification, the independent recalculation check and
  cases the engine deliberately refuses. Sign conventions for debit and
  credit labels require explicit interpretation.
