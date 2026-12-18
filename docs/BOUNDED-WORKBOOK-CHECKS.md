# Bounded workbook checks

Run the full matrix from the repository root with the engine dependencies installed. The release workflow supplies the exact commit via `--frozen-commit`. The script compares the release input hashes before and after the checks and exits unsuccessfully on any mismatch.

```sh
python scripts/bounded_workbook_checks.py --output artifacts/bounded-workbook-checks.json --frozen-commit "$(git rev-parse HEAD)"
PYTHONPATH=engine python -m unittest engine.tests.test_bounded_workbook_checks engine.tests.test_relation_failure_lineage
```

The first command starts the real engine as a child process. The only configured model endpoint is a scripted loopback HTTP server. It proposes sum and count operations, accepts the specified operations at review and repeats the original operation during repair. It never supplies a computed result. The second command runs smaller witnesses and deliberately corrupts candidate outputs to check that the oracle rejects them.

## Finite domain and independent oracle

Each synthetic source is a native Excel table containing exactly two physical transactions. Each amount independently ranges over −1 cent, zero, 1 cent and a missing value. The identifiers match, so equal amounts produce duplicate transactions. Both transactions must count. The two master layouts vary the worksheet, target positions, amount heading, source column order and filename. One has a formatted blank amount target. The other has a stale value of 9999 there. Both explicitly request the sum and row count and contain an existing formula doubling the sum.

Every ordered pair is checked in each layout and each of the three execution modes. This gives 96 audits. The oracle derives the following requirements directly from the two input integers, without reading the engine's plan or using its arithmetic.

| Source amounts | Expected audit | Sum | Count | Doubled sum |
| --- | --- | --- | --- | --- |
| Both supplied | Verified, 54 cases | Exact sum in cents | 2 | Twice the sum |
| Either missing | Partial, 42 cases | Unresolved and cleared | 2 | Unresolved, formula retained and cache cleared |

The harness reopens both the original report and the delivered template. It compares worksheet XML numeric literals, formula text and caches, preserved instructions, styles and target locations. It also checks the delivery digest, exact ledger coverage, physical source rows, missing-value evidence, bounded repair count and unchanged input hashes. Separate regression tests ensure a failed calculation on a completed union cannot report the tables already read as unexamined. Rejected declarations alone receive no credit for reading a source.

These are exhaustive differential checks over the specified finite inputs. They do not prove correctness for arbitrary workbooks, provider interpretations, schedules or Excel's later recalculation. A passing receipt includes both verified and deliberately partial audits. The 42 missing-input cases establish that an unsupported figure cannot be presented as a verified zero within this domain.
