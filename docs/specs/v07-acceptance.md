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

The register commitment covers wording, scope, paths and all links. When a
capability changes, add a positive and a negative regression, inspect the
evidence and review the exact register diff. Recompute the commitment using
`identity(load(REGISTER))` in the verification module and update
`REGISTER_IDENTITY` as part of the reviewed change. A changed source bundle
requires new evidence. Report synthetic and professional outcomes separately.
