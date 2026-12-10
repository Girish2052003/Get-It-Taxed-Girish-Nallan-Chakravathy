"""Typed, reproducible evaluation of predictions, ranks and intervals.

An acquisition score, class label, probability and interval width are distinct
quantities. No metric guesses their meaning from whether labels are numeric.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import math
import statistics
from .algorithms.common import query_groups


EVALUATION_VERSION = 2


class InsufficientComparisons(ValueError):
    pass


class IncompatiblePrediction(ValueError):
    pass


def canonical_label(value):
    if isinstance(value, bool) or value in ("True", "False"):
        return "1" if value is True or value == "True" else "0"
    if isinstance(value, (str, int, float)):
        try:
            number = Decimal(str(value))
            if number.is_finite():
                return format(number.normalize(), "f") if number else "0"
        except InvalidOperation:
            pass
    return str(value)


def numeric(values):
    if not isinstance(values, (list, tuple)):
        raise IncompatiblePrediction("The adapter did not return an aligned prediction list.")
    try:
        result = [float(value) for value in values]
    except (TypeError, ValueError, OverflowError):
        raise IncompatiblePrediction("The selected metric requires finite numeric predictions.") from None
    if any(not math.isfinite(value) for value in result):
        raise IncompatiblePrediction("The selected metric requires finite numeric predictions.")
    return result


def training_scale(labels):
    values = numeric(labels)
    if not values:
        raise ValueError("A stable error scale requires retained training labels.")
    return max(1e-9, max(values) - min(values), abs(statistics.median(values)) * .01)


def binary_probabilities(output, count):
    details = output.get("details", {})
    classes, rows = details.get("classes"), details.get("class_scores")
    if (classes is not None or rows is not None) and not (isinstance(classes, list) and isinstance(rows, list) and len(rows) == count):
        raise IncompatiblePrediction("Declared class probabilities must include aligned classes and rows.")
    if isinstance(classes, list) and isinstance(rows, list) and len(rows) == count:
        classes = [canonical_label(value) for value in classes]
        if "1" not in classes or len(classes) != len(set(classes)):
            raise IncompatiblePrediction("The classifier did not identify a unique positive class.")
        positive = classes.index("1")
        probabilities = []
        for row in rows:
            row = numeric(row)
            if (len(row) != len(classes) or any(value < 0 or value > 1 for value in row)
                    or not math.isclose(sum(row), 1., rel_tol=1e-6, abs_tol=1e-6)):
                raise IncompatiblePrediction("Class probabilities must be normalized and aligned with the declared classes.")
            probabilities.append(row[positive])
        return probabilities
    if output.get("score_kind") not in {"model_probability_uncalibrated", "empirically_calibrated_probability"}:
        raise IncompatiblePrediction("A ranking margin, confidence statistic or interval width is not a binary probability.")
    probabilities = numeric(output.get("scores"))
    if len(probabilities) != count or any(value < 0 or value > 1 for value in probabilities):
        raise IncompatiblePrediction("Binary probabilities must be aligned and between zero and one; they are never clipped.")
    return probabilities


def comparable_groups(samples):
    labels = numeric([sample["y"] for sample in samples])
    result = []
    for group, positions in enumerate(query_groups(samples)):
        counts = Counter(labels[index] for index in positions)
        pairs = (len(positions) * (len(positions) - 1) - sum(count * (count - 1) for count in counts.values())) // 2
        if pairs:
            result.append((group, positions, pairs))
    if not result:
        raise InsufficientComparisons("Ranking evaluation needs different relevance labels within the same query/feedback group.")
    return result


def compatible(target_kind, metric):
    kind = metric["loss_kind"]
    if kind == "grouped_pairwise_error":
        return target_kind in {"ranking", "classification", "regression", "reward"}
    if kind in {"brier", "classification_error"}:
        return target_kind == "classification"
    if kind == "scaled_absolute_error":
        return target_kind in {"regression", "reward"}
    return kind == "scaled_interval_score" and target_kind == "interval"


def prediction_values(output, labels, *, target_kind, metric):
    if not compatible(target_kind, metric):
        raise IncompatiblePrediction("This model's target contract cannot be compared using the selected metric.")
    count, kind = len(labels), metric["loss_kind"]
    if kind == "brier":
        return binary_probabilities(output, count)
    if kind == "classification_error":
        values = output.get("labels")
        if not isinstance(values, list) or len(values) != count:
            raise IncompatiblePrediction("Classification evaluation requires aligned predicted labels.")
        return [canonical_label(value) for value in values]
    if kind == "scaled_interval_score":
        details = output.get("details", {})
        if not math.isclose(float(details.get("alpha", -1)), metric["alpha"], rel_tol=1e-9, abs_tol=1e-9):
            raise IncompatiblePrediction("Interval comparisons require the same nominal coverage.")
        values = details.get("intervals")
        if not isinstance(values, list) or len(values) != count:
            raise IncompatiblePrediction("Interval evaluation requires aligned lower and upper bounds.")
        intervals = [numeric(value) for value in values]
        if any(len(value) != 2 or value[0] > value[1] for value in intervals):
            raise IncompatiblePrediction("Interval bounds must be finite and ordered.")
        return intervals
    if kind == "grouped_pairwise_error" and target_kind == "classification":
        # The positive class is a useful ordering for binary relevance. For a
        # multiclass ordinal relevance target, use the declared expected class.
        if metric.get("relevance_kind") == "binary":
            try:
                return binary_probabilities(output, count)
            except IncompatiblePrediction:
                pass
        details = output.get("details", {})
        classes, rows = details.get("classes"), details.get("class_scores")
        if isinstance(classes, list) and isinstance(rows, list) and len(rows) == count:
            classes = numeric(classes)
            values = []
            for row in rows:
                row = numeric(row)
                if (len(row) != len(classes) or any(p < 0 or p > 1 for p in row)
                        or not math.isclose(sum(row), 1., rel_tol=1e-6, abs_tol=1e-6)):
                    raise IncompatiblePrediction("Ordinal class probabilities are not normalized.")
                values.append(sum(label * probability for label, probability in zip(classes, row)))
            return values
        values = numeric(output.get("labels"))
    elif target_kind == "reward" and kind != "grouped_pairwise_error":
        # Exploration/acquisition scores are never observations of reward.
        values = numeric(output.get("predictions"))
    else:
        values = numeric(output.get("scores") if kind == "grouped_pairwise_error" else output.get("predictions", output.get("scores")))
        if kind == "grouped_pairwise_error" and not output.get("higher_is_better", True):
            values = [-value for value in values]
    if len(values) != count:
        raise IncompatiblePrediction("Predictions do not match the evaluation population.")
    return values


def _quantile(values, probability):
    values = sorted(values)
    position = (len(values) - 1) * probability
    low, high = math.floor(position), math.ceil(position)
    return values[low] + (values[high] - values[low]) * (position - low)


def evaluation_contract(target_kind, training, holdout, outputs):
    labels = [sample["y"] for sample in training]
    all_labels = [canonical_label(sample["y"]) for sample in [*training, *holdout]]
    value = {"version": EVALUATION_VERSION, "target_kind": target_kind}
    if target_kind == "classification":
        binary = set(all_labels) <= {"0", "1"}
        if binary:
            declared = [output.get("details", {}).get("class_scores") is not None or
                        output.get("score_kind") in {"model_probability_uncalibrated", "empirically_calibrated_probability"}
                        for _, output in outputs]
            binary = bool(declared) and all(declared)
            if any(declared) and not binary:
                raise IncompatiblePrediction("The classifier changed its probability contract across evaluation batches.")
            if binary:
                for positions, output in outputs:
                    binary_probabilities(output, len(positions))
        if binary:
            return {**value, "loss_kind": "brier", "baseline": statistics.mean(float(canonical_label(y)) for y in labels)}
        counts = Counter(canonical_label(y) for y in labels)
        return {**value, "loss_kind": "classification_error", "baseline": min(counts, key=lambda label: (-counts[label], label))}
    if target_kind == "ranking":
        training_groups, held_groups = comparable_groups(training), comparable_groups(holdout)
        return {**value, "loss_kind": "grouped_pairwise_error", "baseline": 0.,
                "relevance_kind": "binary" if set(all_labels) <= {"0", "1"} else "graded",
                "training_comparable_groups": len(training_groups), "holdout_comparable_groups": len(held_groups),
                "holdout_comparable_pairs": sum(pairs for _, _, pairs in held_groups)}
    if target_kind in {"regression", "reward"}:
        return {**value, "loss_kind": "scaled_absolute_error", "target_scale": training_scale(labels),
                "baseline": statistics.median(numeric(labels)), "scale_source": "retained_training_labels"}
    if target_kind == "interval":
        alphas = [float(output.get("details", {}).get("alpha", -1)) for _, output in outputs]
        if not alphas or any(not 0 < alpha < 1 or alpha != alphas[0] for alpha in alphas):
            raise IncompatiblePrediction("Interval evaluation needs one explicit nominal coverage.")
        alpha, values = alphas[0], numeric(labels)
        return {**value, "loss_kind": "scaled_interval_score", "target_scale": training_scale(labels),
                "scale_source": "retained_training_labels", "alpha": alpha,
                "baseline": [_quantile(values, alpha / 2), _quantile(values, 1 - alpha / 2)]}
    raise IncompatiblePrediction("This diagnostic algorithm does not define a supervised prediction target.")


def measured_loss(samples, predictions, metric):
    if not samples or len(samples) != len(predictions):
        raise IncompatiblePrediction("Evaluation requires one prediction per observed example.")
    kind = metric["loss_kind"]
    if kind == "classification_error":
        return sum(canonical_label(sample["y"]) != canonical_label(value) for sample, value in zip(samples, predictions)) / len(samples)
    labels = numeric([sample["y"] for sample in samples])
    if kind == "brier":
        values = numeric(predictions)
        if any(y not in (0., 1.) for y in labels) or any(p < 0 or p > 1 for p in values):
            raise IncompatiblePrediction("Brier loss requires actual binary targets and probabilities; no clipping is permitted.")
        return sum((y - p) ** 2 for y, p in zip(labels, values)) / len(labels)
    if kind == "grouped_pairwise_error":
        values = numeric(predictions)
        group_losses = []
        for _, positions, pairs in comparable_groups(samples):
            # Exact concordance in O(n log n), without building a quadratic
            # list of pairs when a large source query reaches the replay store.
            ranks = {value: index + 1 for index, value in enumerate(sorted({values[i] for i in positions}))}
            tree = [0] * (len(ranks) + 1)
            def prefix(index):
                total = 0
                while index:
                    total += tree[index]
                    index -= index & -index
                return total
            seen, error = 0, 0.
            by_label = defaultdict(list)
            for index in positions:
                by_label[labels[index]].append(ranks[values[index]])
            for label in sorted(by_label):
                for rank in by_label[label]:
                    lower, at_most = prefix(rank - 1), prefix(rank)
                    error += seen - at_most + .5 * (at_most - lower)
                for rank in by_label[label]:
                    index = rank
                    while index < len(tree):
                        tree[index] += 1
                        index += index & -index
                    seen += 1
            group_losses.append(error / pairs)
        return statistics.mean(group_losses)
    scale = metric["target_scale"]
    if not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0:
        raise IncompatiblePrediction("The retained evaluation scale is invalid.")
    if kind == "scaled_absolute_error":
        return statistics.mean(abs(y - p) / scale for y, p in zip(labels, numeric(predictions)))
    if kind == "scaled_interval_score":
        alpha = metric["alpha"]
        return statistics.mean(((upper - lower) + 2 / alpha * max(0, lower - y) + 2 / alpha * max(0, y - upper)) / scale
                               for y, (lower, upper) in zip(labels, predictions))
    raise IncompatiblePrediction("The model has an unsupported evaluation metric.")


def baseline_predictions(metric, count):
    return [metric["baseline"] for _ in range(count)]


def extra_metrics(samples, predictions, metric):
    if metric["loss_kind"] != "scaled_interval_score":
        return {}
    labels = numeric([sample["y"] for sample in samples])
    return {"nominal_coverage": 1 - metric["alpha"],
            "observed_coverage": sum(lower <= y <= upper for y, (lower, upper) in zip(labels, predictions)) / len(samples),
            "mean_interval_width": statistics.mean(upper - lower for lower, upper in predictions)}
