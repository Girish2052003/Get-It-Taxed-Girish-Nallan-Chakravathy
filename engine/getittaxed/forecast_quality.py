"""Independent relative errors and an optional final-holdout publication gate."""
from decimal import Decimal as D
from fractions import Fraction

from .forecast_evidence import display

POLICIES = ("report", "not_worse_than_baseline")


def _percentage(numerator, denominator, exact_numerator, exact_denominator):
    if not denominator:
        if exact_denominator:
            raise ArithmeticError("Relative error denominator disagrees.")
        return None
    actual = display(100 * numerator / denominator)
    expected = Fraction(round(100 * exact_numerator / exact_denominator * 10**8), 10**8)
    if Fraction(actual) != expected:
        raise ArithmeticError("Independent relative forecast score disagrees.")
    return actual


def relative_scores(folds):
    actual = [D(row["actual"]) for row in folds]
    prediction = [D(row["prediction"]) for row in folds]
    baseline = [D(row["baseline"]) for row in folds]
    error = sum(abs(a-p) for a, p in zip(actual, prediction, strict=True))
    naive_error = sum(abs(a-p) for a, p in zip(actual, baseline, strict=True))
    mass = sum(map(abs, actual))
    # Rebuild from the recorded text using rational numbers, independently of
    # the Decimal calculations and the model that issued the predictions.
    exact_error = sum(abs(Fraction(row["actual"])-Fraction(row["prediction"])) for row in reversed(folds))
    exact_naive = sum(abs(Fraction(row["actual"])-Fraction(row["baseline"])) for row in reversed(folds))
    exact_mass = sum(abs(Fraction(row["actual"])) for row in reversed(folds))
    if tuple(map(Fraction, (error, naive_error, mass))) != (exact_error, exact_naive, exact_mass):
        raise ArithmeticError("Relative error operands disagree.")
    return {"wape_pct": _percentage(error, mass, exact_error, exact_mass),
            "baseline_wape_pct": _percentage(naive_error, mass, exact_naive, exact_mass),
            "mae_skill_pct": _percentage(naive_error-error, naive_error,
                                         exact_naive-exact_error, exact_naive),
            "baseline_comparison": "better" if error < naive_error else "equal" if error == naive_error else "worse",
            "relative_error_basis": "WAPE uses total absolute actuals. Skill uses naive absolute error. "
                                    "A zero denominator is undefined, not a perfect score."}


def gate(folds, evaluation, cfg):
    """Report/reject; never refit or choose another model after seeing holdout."""
    policy = cfg["forecast_baseline_policy"]
    minimum = cfg["forecast_min_coverage_pct"]
    if policy == "not_worse_than_baseline" and evaluation["baseline_comparison"] == "worse":
        return "Final holdout error exceeds the naive baseline. The selected model was not replaced."
    if Fraction(evaluation["covered"], len(folds)) * 100 < minimum:
        return "Final holdout interval coverage is below the configured minimum."
    return None
