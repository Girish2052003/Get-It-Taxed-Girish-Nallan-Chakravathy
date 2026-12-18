"""SMT checks of the shipped completion rule. Never runs inside the product.

Use PYTHONPATH=engine and install z3-solver in a separate verification environment.
The theorem concerns reconciliation, not how business intent or values were derived.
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
)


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
        "aggregate_only_mutant": {"counterexample": witness, "order": publication._COUNTS}}


if __name__ == "__main__":
    print(json.dumps(prove(), indent=2))
