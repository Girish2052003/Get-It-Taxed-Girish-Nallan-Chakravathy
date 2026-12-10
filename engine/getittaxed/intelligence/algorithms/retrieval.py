"""Corpus-fitted retrieval, latent semantic projection and learned ranking."""
from __future__ import annotations

import hashlib
import math
import random
from collections import Counter

from ..contracts import Algorithm, AlgorithmSpec
from .common import abstain, bound, dot, items, matrix, params, query_groups, result, tokens, training
from .supervised import RANK, standardize


def cosine(a, b):
    return dot(a, b) / max(1e-12, math.sqrt(dot(a, a) * dot(b, b)))


def tfidf(texts, query):
    corpus = [Counter(tokens(text)) for text in texts]
    vocabulary = sorted(set().union(*(set(row) for row in corpus), set(tokens(query))))
    idf = {word: math.log((1 + len(corpus)) / (1 + sum(word in row for row in corpus))) + 1 for word in vocabulary}
    def vector(words):
        counts = Counter(words)
        return [(1 + math.log(counts[word])) * idf[word] if counts[word] else 0 for word in vocabulary]
    return [vector(tokens(text)) for text in texts], vector(tokens(query)), vocabulary


class Retrieval(Algorithm):
    def __init__(self, mode):
        self.mode = mode
        domain = "semantic" if mode == "latent_semantic" else "retrieval"
        capabilities = (("semantic_similarity",) if mode == "latent_semantic" else ()) + ("retrieval_ranking", "memory_ranking", "repair_ranking", "personalization")
        tuning = {"bm25": {"k1": (0.8, 1.5, 2.0), "b": (0.4, 0.75, 0.9)},
                  "minhash": {"permutations": (16, 32, 64)}, "lsh": {"hash_bits": (32, 64, 128)},
                  "latent_semantic": {"components": (2, 4, 8)}, "rrf": {"rank_offset": (20, 60, 100)}}
        self.spec = AlgorithmSpec(mode, domain, capabilities, parameter_space=tuning.get(mode, {}), description={
            "bm25": "Corpus document-frequency and length-normalized BM25 retrieval",
            "tfidf": "Current-corpus TF-IDF cosine retrieval", "latent_semantic": "Corpus-fitted orthogonal latent semantic projection",
            "lsh": "Seeded random-hyperplane cosine locality-sensitive hashes",
            "minhash": "MinHash estimates of token-set Jaccard similarity", "rrf": "Reciprocal-rank fusion of independent rankings",
        }[mode])

    def fit(self, samples, *, config=None, previous=None):
        return {"samples": len(samples), "corpus": [s.get("text", " ".join(map(str, s.get("x", {})))) for s in samples]}

    def run(self, payload, *, state=None, config=None):
        current = items(payload, config)
        texts = [str(x.get("text", "")) for x in current]
        query = str(payload.get("query", ""))
        if not current or not query.strip():
            return abstain("Retrieval needs current items and a query")
        if sum(len(s) for s in texts) > bound(config, "max_text_characters", 1000000, high=10000000):
            raise ValueError("The retrieval text budget was exceeded")
        if self.mode == "bm25":
            rows = [Counter(tokens(text)) for text in texts]
            avg = sum(sum(row.values()) for row in rows) / len(rows) or 1
            k1 = float(params(config).get("k1", 1.5))
            b = float(params(config).get("b", 0.75))
            if k1 <= 0 or not 0 <= b <= 1:
                raise ValueError("Invalid BM25 length-normalization parameters")
            scores = []
            for row in rows:
                score = 0
                for word in set(tokens(query)):
                    frequency = sum(word in doc for doc in rows)
                    idf = math.log(1 + (len(rows) - frequency + .5) / (frequency + .5))
                    tf = row.get(word, 0)
                    score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * sum(row.values()) / avg))
                scores.append(score)
            return result(scores, "bm25_relevance")
        if self.mode == "minhash":
            count = bound(config, "permutations", 32, high=256)
            prime = 2 ** 61 - 1
            rng = random.Random(bound(config, "seed", 17, low=0))
            permutations = [(rng.randrange(1, prime), rng.randrange(prime)) for _ in range(count)]
            def sketch(text):
                hashes = [int.from_bytes(hashlib.sha256(w.encode()).digest()[:8], "big") % prime for w in set(tokens(text))]
                return [min((a * h + b) % prime for h in hashes) for a, b in permutations] if hashes else None
            q = sketch(query)
            scores = []
            for text in texts:
                v = sketch(text)
                scores.append(sum(a == b for a, b in zip(q, v)) / count if q and v else 0)
            return result(scores, "estimated_jaccard", details={"permutations": count})
        if self.mode == "rrf":
            rankings = payload.get("rankings")
            if rankings is None:
                outputs = [Retrieval(name).run(payload, config=config)["scores"] for name in ("bm25", "tfidf")]
                rankings = [sorted(range(len(current)), key=lambda i: (-scores[i], i)) for scores in outputs]
            offset = max(1, float(params(config).get("rank_offset", 60)))
            scores = [0.0] * len(current)
            ids = {str(item.get("id", i)): i for i, item in enumerate(current)}
            for ranking in rankings:
                seen = set()
                for rank, identifier in enumerate(ranking):
                    index = identifier if isinstance(identifier, int) else ids.get(str(identifier))
                    if index is None or not 0 <= index < len(current) or index in seen:
                        raise ValueError("Fusion ranking contains an unknown or duplicate item")
                    seen.add(index)
                    scores[index] += 1 / (offset + rank + 1)
            return result(scores, "reciprocal_rank_fusion")
        data, q, vocabulary = tfidf(texts, query)
        if len(vocabulary) > bound(config, "max_terms", 4096):
            raise ValueError("The retrieval vocabulary budget was exceeded")
        if self.mode == "lsh":
            rng = random.Random(bound(config, "seed", 17, low=0))
            planes = [[rng.gauss(0, 1) for _ in vocabulary] for _ in range(bound(config, "hash_bits", 64, high=256))]
            query_bits = [dot(q, p) >= 0 for p in planes]
            scores = [sum((dot(row, p) >= 0) == bit for p, bit in zip(planes, query_bits)) / len(planes) for row in data]
            return result(scores, "random_hyperplane_collision_fraction")
        if self.mode == "latent_semantic":
            rng = random.Random(bound(config, "seed", 17, low=0))
            basis = []
            for _ in range(min(bound(config, "components", 4, high=32), len(vocabulary), len(data))):
                vector = [rng.uniform(-1, 1) for _ in vocabulary]
                for _ in range(bound(config, "power_iterations", 16, high=100)):
                    weights = [dot(row, vector) for row in data]
                    vector = [sum(w * row[j] for w, row in zip(weights, data)) for j in range(len(vocabulary))]
                    for component in basis:
                        projection = dot(component, vector)
                        vector = [v - projection * c for v, c in zip(vector, component)]
                    norm = math.sqrt(dot(vector, vector))
                    if norm < 1e-12:
                        break
                    vector = [v / norm for v in vector]
                if math.sqrt(dot(vector, vector)) > 1e-8:
                    basis.append(vector)
            q = [dot(q, component) for component in basis]
            data = [[dot(row, component) for component in basis] for row in data]
        return result([cosine(row, q) for row in data], "latent_cosine" if self.mode == "latent_semantic" else "tfidf_cosine")


class PairwiseRanker(Algorithm):
    spec = AlgorithmSpec("pairwise_ranker", "retrieval", ("retrieval_ranking",) + RANK,
                         supervised=True, online=True, min_samples=4, target_kind="ranking", description="Group-aware pairwise hinge-loss learning-to-rank")

    def fit(self, samples, *, config=None, previous=None):
        samples = training(samples, config)
        if not samples:
            return previous or {}
        data, names = matrix(samples, (previous or {}).get("features"), config)
        data, mean, scale = standardize(data, previous)
        weights = list((previous or {}).get("weights", [0.0] * len(data[0])))
        groups = query_groups(samples)
        pairs = []
        limit = bound(config, "max_pairs", 2048)
        for group in groups:
            for i in group:
                for j in group:
                    if float(samples[i]["y"]) > float(samples[j]["y"]):
                        pairs.append((i, j))
                        if len(pairs) >= limit:
                            break
                if len(pairs) >= limit:
                    break
            if len(pairs) >= limit:
                break
        for epoch in range(bound(config, "epochs", 20, high=500)):
            for i, j in pairs:
                difference = [a - b for a, b in zip(data[i], data[j])]
                if dot(weights, difference) < 1:
                    weights = [w + .05 / math.sqrt(1 + epoch) * x for w, x in zip(weights, difference)]
        return {"features": names, "mean": mean, "scale": scale, "weights": weights, "pairs": len(pairs), "samples": len(samples)}

    def run(self, payload, *, state=None, config=None):
        if not state or not state.get("pairs"):
            return abstain("Learning-to-rank needs different relevance labels within the same audit query")
        data, _ = matrix(items(payload, config), state["features"], config)
        data, _, _ = standardize(data, state)
        return result([dot(state["weights"], row) for row in data], "learned_rank_margin")
