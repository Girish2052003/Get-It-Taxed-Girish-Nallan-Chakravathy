# Explicit partial table publication checkpoint

The shared execution, independent verification, scheduler, durable ledger and
publication path now implement the finite partial final-projection contract
documented in `docs/specs/interfaces.md`. This checkpoint does not claim complete
legacy grammar migration or unrestricted financial correctness.

The synthetic acceptance workbook requests Item, Sales, Returns, Return
percentage and Stock in noncontiguous physical columns. Its native source table
proves two records and exact sales/return amounts but has no stock binding. The
published workbook retains 100/-30/0.3 and 200/-20/0.1 in the requested cells,
preserves the percentage styles, original headings and spacer, clears both stock
outputs, and marks them unresolved with source-backed evidence links. An original
formula depending on stock keeps its text with no accepted cache. A shorter
proved population clears the owned stale tail. No successful receipt or financial
learning event is emitted for the partial table.

Fifteen focused partial-table cases cover explicit declarations and original
citations, absent-flag whole-task behavior, per-row missing operands, source and
requirement completeness, atomic selection/group/order failures, sorted-row
lineage, terminal all-unknown projections, required unknown dropdowns, narrowly
allowed final zero denominators, and unchanged general arithmetic failures.
They also exercise the real subprocess scheduler, immutable separate receipt
history, verifier-only restart readmission, changed-source rejection without an
attempt refund, exact saved-workbook reconstruction, and rejected tampering of
known writes, invented zeroes, unknown positions/reasons and lineage.

The initial affected regression command passed 66 cases:

```text
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_partial_table_publication engine.tests.test_output_contract engine.tests.test_noncontiguous_outputs engine.tests.test_publication_integrity engine.tests.test_retained_receipt_readmission engine.tests.test_partial_inventory_publication engine.tests.test_worker_input_isolation -q
```

After adding the remaining boundary cases and the dropdown/zero-denominator
handling, the focused partial/publication command passed 26 cases:

```text
PYTHONPATH=engine .venv/bin/python -m unittest engine.tests.test_partial_table_publication engine.tests.test_publication_integrity -q
```

The complete affected set contains 71 unique tests across those runs. Compiler
lowering and its original-AST migration acceptance are a separate coordinated
change. Native release validation remains a separate gate.

The subsequent archive-reader integration adds one passing regression: a ZIP
containing the generated native source table and a text note preserves the
proved sales/returns/ratio subset. Completely admitted `archive` and `text_only`
statuses are accepted; the existing independent catalogue and archive-member
reconstruction still establish their complete populations. Error-bearing or
incomplete archives remain ineligible. This brings the affected measured set to
72 unique cases without repeating the full suite.

Two subsequent focused tests passed for current-cited final `NA()` availability
rules. Both arithmetic paths preserve a known selected branch and explicitly
withhold the `NA()` branch. An uncited availability expression fails grounding,
absent partial opt-in retains whole-task failure, and `NA()` in an intermediate
projection still withholds the entire table. This is a finite intentional
unknown marker, not general acceptance of worksheet errors.
