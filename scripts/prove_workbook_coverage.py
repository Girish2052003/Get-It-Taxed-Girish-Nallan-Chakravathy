"""SMT checks of completion, grid sums and example scope filters. Never runs inside the product.

Use PYTHONPATH=engine and install z3-solver in a separate verification environment.
The obligations cover specific arithmetic and selection rules. Business intent and arbitrary
workbook interpretation remain outside these proofs.
"""
from __future__ import annotations

import json
from pathlib import Path
import hashlib

from getittaxed import publication

OBLIGATIONS = (
    "completion iff positive complete partition",
    "no unresolved cell accepted",
    "no empty scope accepted",
    "no omitted or duplicate count",
    "closure under independent branch addition",
    "spaced setting preserves exact per-row contributions",
    "source grid decimal units preserve sums across the admitted exponents",
    "blank detail and grouped plans select the same intended rows",
)


GRID_INPUTS = ("deterministic/keyed_rows.py", "deterministic/template_semantics.py", "source_grid.py",
               "deterministic/compiler.py", "deterministic/filtered_grids.py", "execution.py", "sources.py")


def _prove_compiled_selection(discharge, z3):
    """Extract the two planned predicates, then reason about an arbitrary row."""
    import tempfile
    from openpyxl import Workbook
    from getittaxed import execution, sources, workbooks
    from getittaxed.deterministic import DeterministicPlanner

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        source = root / "source"
        source.mkdir()
        (source / "rows.json").write_text(json.dumps([
            {"Ref": "007", "Region": "East", "Amount": "5"},
            {"Ref": "007", "Region": "West", "Amount": "7"}]), encoding="utf-8")
        book = Workbook()
        book.active.title = "Detail"
        book.active.append(["Ref", None, "Amount"])
        book.create_sheet("Summary").append(["Ref", None, "Sum of Amount"])
        settings = book.create_sheet("Options")
        settings["D5"], settings["G5"] = "Setting", "Value"
        settings["D6"], settings["G6"] = "Region", "West"
        path = root / "blank.xlsx"
        book.save(path)
        book.close()
        template = workbooks.inspect_template(path)
        inventory = sources.index_sources(source, root / "index")
        plan = DeterministicPlanner(root / "planner").build(template, inventory)
        context = dict(template_path=str(path), inventory=inventory, scope=plan["scope"],
                       cell_input_policy=execution.build_cell_input_policy(plan, template))
        if sorted(t["sheet"] for t in plan["tasks"]) != ["Detail", "Summary"]:
            raise AssertionError("Expected one detail and one grouped task")
        predicates = {}
        region = z3.String("source_region")
        for task in plan["tasks"]:
            execution.validate_task_grounding(task, context)
            op = task["operation"]
            selection = op if task["sheet"] == "Detail" else op["relation"]
            if selection["type"] not in ("table", "group"):
                raise AssertionError("Unexpected filter location")
            item, = selection["filters"]
            if (item["field"], item["op"], item["value_type"]) != ("Region", "eq", "exact"):
                raise AssertionError("Only exact Region selections are modeled")
            predicates[task["sheet"]] = region == item["value"]
    amount, prior = z3.Ints("row_amount previous_group_total")
    wanted = region == "West"
    discharge("blank detail and grouped plans select the same intended rows", z3.Or(
        z3.Xor(predicates["Detail"], wanted), z3.Xor(predicates["Summary"], wanted),
        prior + z3.If(predicates["Summary"], amount, 0) != z3.If(wanted, prior + amount, prior)))


def _prove_grid(discharge, z3):
    from getittaxed.deterministic.keyed_rows import _external_settings, _setting_filters
    from getittaxed.source_grid import _numeric

    # Ask production code for the exact filters from three literal layouts.
    # Model one arbitrary source row, already matched to a report identifier.
    # A missing predicate must allow a nonzero amount from a different region.
    region, amount = z3.String("region"), z3.Int("amount_in_cents")
    wanted = z3.If(region == "West", amount, 0)
    failures = []
    for column in ("B", "G", "XFD"):
        values = {"A1": "Setting", column+"1": "Value", "A2": "Region", column+"2": "West"}
        cells = {("Options", address): {"address": address, "value": value, "data_type": "s"}
                 for address, value in values.items()}
        pairs = _external_settings(cells, "Rows", {"region", "amount", "ref"})
        if pairs is None:
            raise AssertionError("A supported declaration was unresolved")
        predicates = []
        for item in _setting_filters(pairs):
            if (item["field"], item["op"], item["value_type"]) != ("Region", "eq", "exact"):
                raise AssertionError("The scope proof only models exact Region comparisons")
            predicates.append(region == item["value"])
        failures.append(z3.If(z3.And(*predicates), amount, 0) != wanted)
    discharge("spaced setting preserves exact per-row contributions", z3.Or(*failures))
    mutant = z3.Solver()
    mutant.add(region == "East", amount == 500, amount != wanted)
    if mutant.check() != z3.sat:
        raise AssertionError("Dropping the setting should admit an incorrect amount")

    # Extract the scale from each production unit literal. For an arbitrary
    # signed coefficient and any exact prior total, adding that coefficient
    # in the chosen units must agree with independent rational arithmetic.
    coefficient, prior = z3.Ints("coefficient prior_scaled_sum")
    scale = 10**300
    mismatches = []
    for power in range(-300, 301):
        unit = _numeric(f"1e{power}")
        if type(unit) is not int:
            raise AssertionError("Missing or nonintegral grid unit")
        left = (prior + coefficient * unit) * 10**max(-power, 0)
        right = prior * 10**max(-power, 0) + coefficient * 10**max(power, 0) * scale
        mismatches.append(left != right)
    discharge("source grid decimal units preserve sums across the admitted exponents", z3.Or(*mismatches))


def prove():
    import z3

    checks = []

    def discharge(name, counterexample):
        solver = z3.Solver()
        solver.set(timeout=20_000)
        solver.add(counterexample)
        result = solver.check()
        if result != z3.unsat:
            details = solver.model() if result == z3.sat else solver.reason_unknown()
            raise AssertionError(f"{name} returned {result}: {details}")
        checks.append({"obligation": name, "counterexample": str(result)})

    def accepted(metrics):
        return z3.And(*[n >= 0 for n in metrics], *publication.coverage_conditions(*metrics))

    x = z3.Ints("accounted preserved required verified no_match unresolved")
    y = z3.Ints("other_accounted other_preserved other_required other_verified other_no_match other_unresolved")
    total, preserved, required, verified, empty, pending = x
    # An independently stated exact partition. The two terminal checked outcomes
    # are explicit and a legitimately empty selection is never silently counted as a figure.
    specification = z3.And(preserved >= 0, verified >= 0, empty >= 0, pending == 0,
                           total > preserved, total - preserved == required, required == verified + empty)
    discharge("completion iff positive complete partition", z3.Xor(accepted(x), specification))
    discharge("no unresolved cell accepted", z3.And(accepted(x), pending != 0))
    discharge("no empty scope accepted", z3.And(accepted(x), required == 0))
    discharge("no omitted or duplicate count", z3.And(accepted(x), total - preserved != verified + empty))
    discharge("closure under independent branch addition",
              z3.And(accepted(x), accepted(y), z3.Not(accepted([a+b for a, b in zip(x,y)]))))
    _prove_grid(discharge, z3)
    _prove_compiled_selection(discharge, z3)
    # Two distinct incomplete branches can cancel their count errors in a total.
    # Require an actual witness for this negative control, not a vacuous pass.
    solver = z3.Solver()
    solver.add(*[n >= 0 for n in x+y], required > 0, y[2] > 0,
               z3.Not(accepted(x)), z3.Not(accepted(y)), accepted([a+b for a, b in zip(x,y)]))
    if solver.check() != z3.sat:
        raise AssertionError("Aggregate-only mutant must have a counterexample")
    model = solver.model()
    witness = [[model.eval(n).as_long() for n in item] for item in (x,y)]
    for counts in witness:
        if publication.complete_counts(dict(zip(publication._COUNTS,counts))):
            raise AssertionError("Concrete branch checker accepted a counterexample")
    if tuple(item["obligation"] for item in checks) != OBLIGATIONS:
        raise AssertionError("The completed obligations do not match the release contract")
    return {"solver": z3.get_version_string(), "proof_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_sha256": hashlib.sha256(
        Path(publication.__file__).read_bytes()).hexdigest(), "checks": checks,
        "grid_sha256": {name: hashlib.sha256((Path(publication.__file__).parent / name).read_bytes()).hexdigest()
                        for name in GRID_INPUTS},
        "aggregate_only_mutant": {"counterexample": witness, "order": publication._COUNTS}}


if __name__ == "__main__":
    print(json.dumps(prove(), indent=2))
