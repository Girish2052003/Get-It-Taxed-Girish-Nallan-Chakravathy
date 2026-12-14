"""Chronological model selection over a common, bounded population of leads.

Selection, calibration and final holdout are disjoint. Only selection targets
can contribute to model choice. The independently reconstructed triangular
population gives all candidates identical pairs, including calendar embargoes.
"""
from collections import defaultdict
from decimal import Decimal as D
from fractions import Fraction

from .forecast_evidence import digest, score, verify_errors


def selected_leads(requested, horizon, selection_windows):
    # Auto balances lead coverage and independent origins. An explicit longer
    # choice uses every supported lead, never beyond the observed selection set.
    return min(horizon, selection_windows, requested or max(1, min(8, selection_windows // 2)))


def evaluate(observed, start, end, lead_offset, lead_count, estimate, budget):
    if (type(lead_count) is not int or lead_count < 1 or start < 1
            or end <= start + lead_offset or lead_count > end-start-lead_offset):
        raise ValueError("Invalid chronological model selection population.")
    by_lead = defaultdict(list)
    for origin in range(start, end - lead_offset):
        budget()
        count = min(lead_count, end - origin - lead_offset)
        predictions = estimate(origin, count + lead_offset)
        if len(predictions) != count + lead_offset:
            raise ArithmeticError("Incomplete model selection predictions.")
        for lead, prediction in enumerate(predictions[lead_offset:], lead_offset + 1):
            target = origin + lead - 1
            by_lead[lead].append({
                "trained_through": observed[origin - 1]["date"],
                "date": observed[target]["date"], "actual": observed[target]["value"],
                "prediction": format(prediction, "f"),
            })
    scores, errors, exact = [], [], []
    for lead in range(lead_offset+1, lead_offset+lead_count+1):
        folds = by_lead[lead]
        # Independent target-first enumeration: prove every expected pair
        # occurs once, with its correct historical amount and prefix endpoint.
        expected = list(range(start + lead - 1, end))
        if len(folds) != len(expected):
            raise ArithmeticError("Incomplete chronological selection lead.")
        for row, target in zip(folds, expected, strict=True):
            if (row["date"] != observed[target]["date"]
                    or row["actual"] != observed[target]["value"]
                    or row["trained_through"] != observed[target - lead]["date"]
                    or row["trained_through"] >= row["date"]):
                raise ArithmeticError("Model selection used incorrect dates or values.")
        decimal_errors = [D(row["actual"])-D(row["prediction"]) for row in folds]
        rational_errors = [Fraction(row["actual"])-Fraction(row["prediction"]) for row in reversed(folds)]
        result = score(decimal_errors)
        verify_errors(rational_errors, result)
        absolute = sum(map(abs, decimal_errors))
        squared = sum(e*e for e in decimal_errors)
        if Fraction(absolute) != sum(map(abs, rational_errors)) or Fraction(squared) != sum(e*e for e in rational_errors):
            raise ArithmeticError("Independent per-lead selection loss disagrees.")
        scores.append({"lead": lead, **result, "absolute_loss_sum": format(absolute, "f"),
                       "squared_loss_sum": format(squared, "f"), "folds_sha256": digest(folds)})
        errors.extend(decimal_errors)
        exact.extend(rational_errors)
    total = score(errors)
    verify_errors(exact, total)
    absolute_loss = sum(map(abs, errors))
    squared_loss = sum(e*e for e in errors)
    if (Fraction(absolute_loss) != sum(map(abs, exact))
            or Fraction(squared_loss) != sum(e*e for e in exact)):
        raise ArithmeticError("Independent model selection losses disagree.")
    return {"scores": total, "by_lead": scores, "origins": end-start-lead_offset,
            "absolute_loss": absolute_loss, "squared_loss": squared_loss,
            "first_target": observed[start+lead_offset]["date"],
            "last_target": observed[end-1]["date"],
            "population_sha256": digest([[lead, [(row["trained_through"], row["date"])
                                   for row in by_lead[lead]]] for lead in sorted(by_lead)])}
