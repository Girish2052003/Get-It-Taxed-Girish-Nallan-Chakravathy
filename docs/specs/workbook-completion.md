# Workbook completion and its limits

An audit can have several reports. A run can be verified only when every expected branch has a distinct report, a verified status and no open issues. Each branch must meet the cell count checks independently. Combining counters first can conceal one branch's shortage behind another's excess.

The final publication ledger classifies cells as preserved, verified, unresolved or having no matching records. For each branch, let A be all accounted cells, P preserved cells, R required cells, V verified cells, E cells with no matching records and U unresolved cells. Each count must be a nonnegative integer. The shipped test in `publication.coverage_conditions` requires all four conditions.

- A = P + R
- R = V + E + U
- R > 0
- U = 0

Consequently a completed report has at least one requested cell and exactly V + E requested cells. A review-only workbook can correctly record a verified empty selection. A verified blank must have an explicit write. A missing write cannot be interpreted as a checked blank. Numeric zero and Boolean false are filled values.

Run the following checks from the repository root in an isolated test environment with the engine dependencies installed.

```sh
python -m pip install z3-solver==4.13.4.0
PYTHONPATH=engine python scripts/prove_workbook_coverage.py
PYTHONPATH=engine python -m unittest engine.tests.test_publication_coverage engine.tests.test_review_receipts
```

The solver evaluates the production arithmetic expressions over unbounded mathematical integers. The check rejects an unknown result. It also requires a concrete counterexample to a weaker rule that checks totals alone. The tests exercise type validation, individually inconsistent counts, wrong or repeated branch indices, missing reports, duplicate writes and partial results. The solver assumes the nonnegative integer type checks have passed. It does not prove that the workbook parser found all requirements, that the selected rows are appropriate or that the reported amounts are correct. Those require separate source, arithmetic and workbook checks.
