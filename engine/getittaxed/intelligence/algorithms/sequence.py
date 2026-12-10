"""Fitted sequence labels and a small trainable reconstruction network."""
from __future__ import annotations

import math
import random
from collections import Counter

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, dot, features, items, matrix, result, sequence_groups, training
from .supervised import standardize


class HiddenMarkov(Algorithm):
    spec = AlgorithmSpec("hidden_markov", "spreadsheet", ("spreadsheet_structure",), input_kind="sequence", supervised=True,
                         min_samples=4, description="Supervised categorical HMM with learned transitions/emissions and Viterbi decoding")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        classes = sorted({str(s["y"]) for s in samples})
        if not classes:
            return {}
        emissions, transitions, starts = {c: Counter() for c in classes}, {c: Counter() for c in classes}, Counter()
        for group in sequence_groups(samples):
            prior = None
            for index in group:
                sample = samples[index]
                label = str(sample["y"])
                emissions[label].update({k: max(0, v) for k, v in features(sample).items()})
                if prior is None:
                    starts[label] += 1
                else:
                    transitions[prior][label] += 1
                prior = label
        return {"classes": classes, "emissions": {k: dict(v) for k, v in emissions.items()},
                "transitions": {k: dict(v) for k, v in transitions.items()}, "starts": dict(starts), "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        current = items(payload, config)
        if not current or not state or not state.get("classes"):
            return abstain("Sequence labels need training from approved row-role sequences")
        classes = state["classes"]
        vocabulary = set().union(*(set(row) for row in state["emissions"].values()))
        def emission(item, label):
            counts = state["emissions"][label]
            denominator = sum(counts.values()) + max(1, len(vocabulary))
            return sum(max(0, v) * math.log((counts.get(k, 0) + 1) / denominator) for k, v in features(item).items() if k in vocabulary)
        start_total = sum(state["starts"].values()) + len(classes)
        scores = [math.log((state["starts"].get(c, 0) + 1) / start_total) + emission(current[0], c) for c in classes]
        paths = [[c] for c in classes]
        for item in current[1:]:
            next_scores, next_paths = [], []
            for label in classes:
                alternatives = []
                for j, prior in enumerate(classes):
                    transition = state["transitions"][prior]
                    alternatives.append(scores[j] + math.log((transition.get(label, 0) + 1) / (sum(transition.values()) + len(classes))))
                best = max(range(len(classes)), key=alternatives.__getitem__)
                next_scores.append(alternatives[best] + emission(item, label))
                next_paths.append(paths[best] + [label])
            scores, paths = next_scores, next_paths
        best = max(range(len(classes)), key=scores.__getitem__)
        labels = paths[best]
        # Forward/backward marginals are probabilities for model evaluation;
        # the chosen Viterbi path and its emissions remain explicit outputs.
        def logsum(values):
            maximum = max(values)
            return maximum + math.log(sum(math.exp(value - maximum) for value in values))
        emissions = [[emission(item, label) for label in classes] for item in current]
        transitions = [[math.log((state["transitions"][prior].get(label, 0) + 1) /
                                (sum(state["transitions"][prior].values()) + len(classes)))
                        for label in classes] for prior in classes]
        forward = [[math.log((state["starts"].get(c, 0) + 1) / start_total) + emissions[0][j] for j, c in enumerate(classes)]]
        for t in range(1, len(current)):
            forward.append([emissions[t][j] + logsum([forward[-1][k] + transitions[k][j] for k in range(len(classes))])
                            for j in range(len(classes))])
        backward = [[0.] * len(classes) for _ in current]
        for t in range(len(current) - 2, -1, -1):
            backward[t] = [logsum([transitions[j][k] + emissions[t + 1][k] + backward[t + 1][k] for k in range(len(classes))])
                           for j in range(len(classes))]
        likelihood = logsum(forward[-1])
        probabilities = [[math.exp(a + b - likelihood) for a, b in zip(left, right)] for left, right in zip(forward, backward)]
        probabilities = [[p / sum(row) for p in row] for row in probabilities]
        return result([emission(item, label) for item, label in zip(current, labels)], "chosen_state_log_emission", labels=labels,
                      details={"sequence_log_likelihood": likelihood, "viterbi_log_probability": scores[best], "method": "supervised_viterbi",
                               "classes": classes, "class_scores": probabilities})


class Autoencoder(Algorithm):
    spec = AlgorithmSpec("autoencoder", "spreadsheet", ("spreadsheet_structure", "anomaly_detection", "pattern_discovery"),
                         complexity=4, description="Trained tanh bottleneck autoencoder with reconstruction-error scoring")

    def fit(self, samples, *, config=None, previous=None):
        data, names = matrix(samples, config=config)
        if len(data) < 2 or not names:
            return {}
        data, mean, scale = standardize(data)
        data = [[max(-3, min(3, x)) for x in row[:-1]] for row in data]
        width = len(names)
        hidden = min(width, bound(config, "hidden_units", max(1, width // 2), high=128))
        rng = random.Random(bound(config, "seed", 17, low=0))
        encoder = [[rng.uniform(-.1, .1) for _ in range(width + 1)] for _ in range(hidden)]
        decoder = [[rng.uniform(-.1, .1) for _ in range(hidden + 1)] for _ in range(width)]
        for _ in range(bound(config, "epochs", 40, high=300)):
            for row in data:
                encoded = [math.tanh(dot(w, row + [1])) for w in encoder]
                predicted = [dot(w, encoded + [1]) for w in decoder]
                delta_out = [max(-10, min(10, (p - x) / width)) for p, x in zip(predicted, row)]
                delta_hidden = [(1 - encoded[j] ** 2) * sum(delta_out[k] * decoder[k][j] for k in range(width)) for j in range(hidden)]
                for k in range(width):
                    decoder[k] = [w - .03 * delta_out[k] * x for w, x in zip(decoder[k], encoded + [1])]
                for j in range(hidden):
                    encoder[j] = [w - .03 * delta_hidden[j] * x for w, x in zip(encoder[j], row + [1])]
        return {"features": names, "mean": mean, "scale": scale, "encoder": encoder, "decoder": decoder, "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        current = items(payload, config)
        state = state or self.fit(current, config=config)
        if not state:
            return abstain("Reconstruction learning needs at least two numeric observations")
        data, _ = matrix(current, state["features"], config)
        data, _, _ = standardize(data, state)
        scores, embeddings = [], []
        for values in data:
            row = values[:-1]
            hidden = [math.tanh(dot(w, row + [1])) for w in state["encoder"]]
            reconstructed = [dot(w, hidden + [1]) for w in state["decoder"]]
            scores.append(sum((a - b) ** 2 for a, b in zip(row, reconstructed)) / len(row))
            embeddings.append(hidden)
        return result(scores, "reconstruction_mean_squared_error", details={"embeddings": embeddings, "training_samples": state["samples"]})
