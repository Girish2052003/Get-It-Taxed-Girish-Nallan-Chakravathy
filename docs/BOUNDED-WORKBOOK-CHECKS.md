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

## Selection, indexing and result access

Run the following checks from the repository root. The proof uses the release solver version 4.13.4.0 in a separate test environment.

```sh
PYTHONPATH=engine python -m unittest engine.tests.test_spaced_settings engine.tests.test_grid_exact_sums engine.tests.test_control_workbook_availability engine.tests.test_audit_stop_details
PYTHONPATH=engine python scripts/prove_workbook_coverage.py
```

The regression workbook has two rows for the same West identifier and an additional East record. Dropping the selection gives 12. The expected total is 7. A second identifier, with different leading zeroes, has a negative amount. All three modes must preserve the original keys, layout and setting, and save both expected amounts in the underlying report and its delivered copy. Another test checks every legal separation between a setting in column A and a value header to its right. Conflicting value headers must block an unqualified total.

The solver reads the emitted equality predicates for three specific settings layouts. It checks each matched identifier's contribution for any region string and integer amount in cents. A negative control drops the region predicate and admits an out-of-scope contribution. The proof also compares the 601 decimal unit factors produced by the source grid reader against exact arithmetic for arbitrary integer coefficients and prior scaled sums. Unit tests check parsing against a separate rational oracle. These checks cover arithmetic and the stated layouts. They cannot establish the meaning of arbitrary user instructions, provider behavior or completion within a time limit.

The transfer tests exercise the publication decision over 351 combinations of metadata. They also withdraw an old workbook, replace it under the same name, and change a digest during a read. A new publication must be listed again before transfer. Active, failed and demonstration runs return a safe next action when there is no transferable workbook.

## Blank grids and multiple files

The blank detail and summary sheets share one literal selection. The solver checks the two predicates emitted for this example against an arbitrary row and checks its contribution to a running group sum. Separate tests change the field, filter, scope, grouping, references and destination. They check that the verifier rejects the changes even without compiler metadata.

Run these checks to compare the indexed data and reopen both copies of the saved reports.

```sh
PYTHONPATH=engine python -m unittest engine.tests.test_multitable_scan
python -B scripts/check_multifile_delivery.py --files 31 --rows 1000
```

The reader test compares one data scan with separate scans on a sheet with native tables, totals, outside records and unavailable values. The multi-file test generates 31 independent workbooks. It checks every numeric input against the worksheet XML and compares output values with an independent sum in cents. A second population introduces a fraction of a cent that takes the total beyond Excel's precision. Without a rounding instruction, the count remains available and the sum and dependent formula cache stay empty. With explicit half-up rounding, the saved total must be 1,047,157.80 and the formula must yield 2,094,315.60 at the default size. Each scenario runs in all three modes with a scripted loopback provider.
