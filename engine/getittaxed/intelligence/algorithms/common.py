"""Small, bounded numerical helpers. These numbers are advice, never money."""
from __future__ import annotations

import math
import re
from collections import Counter


def params(config):
    return config or {}


def bound(config, key, default, low=1, high=100000):
    value = int(params(config).get(key, default))
    if not low <= value <= high:
        raise ValueError(f"{key} must be between {low} and {high}")
    return value


def number(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("ML inputs must be finite numbers")
    return result


def tokens(text):
    return re.findall(r"\w+", str(text).casefold(), re.UNICODE)


def features(item):
    raw = item.get("features", item.get("x", {}))
    result = {}
    for key, value in raw.items():
        if isinstance(value, (int, float, bool)):
            result[str(key)] = number(value)
        elif isinstance(value, str):
            try:
                result[str(key)] = number(value)
            except ValueError:
                result[f"{key}={value}"] = 1.0
    for token, count in Counter(tokens(item.get("text", ""))).items():
        result["word:" + token] = float(count)
    return result


def items(payload, config=None):
    result = payload.get("items", [])
    if not isinstance(result, list) or len(result) > bound(config, "max_items", 2048):
        raise ValueError("The intelligence item budget was exceeded")
    return result


def training(samples, config=None):
    if not isinstance(samples, list) or len(samples) > bound(config, "max_samples", 8192):
        raise ValueError("The intelligence training budget was exceeded")
    return [s for s in samples if "y" in s and s["y"] is not None]


def query_groups(samples):
    """Comparable candidates share both an outer audit and an inner query."""
    groups = {}
    for index, sample in enumerate(samples):
        metadata = sample.get("metadata") or {}
        metadata = metadata if isinstance(metadata, dict) else {}
        key = (str(sample.get("group", "")), str(metadata.get("query_id", "")))
        groups.setdefault(key, []).append(index)
    return list(groups.values())


def sequence_groups(samples):
    """Return index sequences without inventing adjacency across tables or gaps.

    Generic examples without sequence metadata keep their original audit-group
    sequence. Explicit physical sequences require a table identity and consecutive
    integer positions. A missing position is a singleton and breaks continuity.
    """
    buckets = {}
    for index, sample in enumerate(samples):
        metadata = sample.get("metadata") or {}
        metadata = metadata if isinstance(metadata, dict) else {}
        explicit = "sequence_id" in metadata or "sequence_position" in metadata
        identity = metadata.get("sequence_id")
        if explicit and (identity is None or not str(identity)):
            key = (str(sample.get("group", "")), "unidentified", index)
        else:
            key = (str(sample.get("group", "")), "physical" if explicit else "generic", str(identity) if explicit else "")
        buckets.setdefault(key, []).append((index, metadata.get("sequence_position"), explicit))
    sequences = []
    for rows in buckets.values():
        if not rows[0][2]:
            sequences.append([index for index, _, _ in rows])
            continue
        current, previous = None, None
        for index, position, _ in rows:
            if type(position) is not int or position < 0:
                sequences.append([index])
                current, previous = None, None
                continue
            if previous is None or position != previous + 1:
                current = []
                sequences.append(current)
            current.append(index)
            previous = position
    return sorted(sequences, key=lambda group: group[0])


def matrix(rows, names=None, config=None):
    maps = [features(row) for row in rows]
    if names is None:
        names = sorted({key for row in maps for key in row})
        if len(names) > bound(config, "max_features", 256):
            raise ValueError("The intelligence feature budget was exceeded")
    return [[row.get(key, 0.0) for key in names] for row in maps], names


def dot(left, right):
    return sum(a * b for a, b in zip(left, right))


def distance(left, right):
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(left, right)))


def sigmoid(x):
    return 1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, x))))


def softmax(values):
    if not values:
        return []
    maximum = max(values)
    weights = [math.exp(v - maximum) for v in values]
    total = sum(weights)
    return [v / total for v in weights]


def result(scores, kind="similarity", higher=True, **details):
    if any(not math.isfinite(float(x)) for x in scores):
        raise ValueError("An algorithm returned a non-finite score")
    return {"status": "ok", "scores": list(scores), "score_kind": kind,
            "higher_is_better": higher, **details}


def abstain(reason="A trained model or more current evidence is needed"):
    return {"status": "insufficient_data", "scores": [], "score_kind": "none",
            "higher_is_better": True, "abstention_reason": reason}


def solve(matrix_, vector):
    """Pivoted Gauss-Jordan solve for small bounded systems."""
    n = len(vector)
    a = [list(map(float, row)) + [float(vector[i])] for i, row in enumerate(matrix_)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(a[r][i]))
        if abs(a[pivot][i]) < 1e-12:
            raise ValueError("Singular numerical model")
        a[i], a[pivot] = a[pivot], a[i]
        divisor = a[i][i]
        a[i] = [v / divisor for v in a[i]]
        for j in range(n):
            if j != i:
                factor = a[j][i]
                a[j] = [x - factor * y for x, y in zip(a[j], a[i])]
    return [row[-1] for row in a]
