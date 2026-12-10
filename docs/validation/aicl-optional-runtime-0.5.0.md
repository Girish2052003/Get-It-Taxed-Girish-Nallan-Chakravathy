# Actual optional ML execution for 0.5.0

On 10 December 2026, the implementation executed all 18 optional adapters against
their actual libraries in an isolated development environment. It also imported
a real native-library pack into the clean application Python environment and
fitted/predicted through the separate learning worker. These were local tests
with synthetic records. No client documents, accounts or financial values were
used.

The machine-readable receipts include source SHA-256 fingerprints, the measured
platform, exact library versions and individual result types:

- [All optional adapters](aicl-optional-adapters-0.5.0.json).
- [Native pack admission and worker execution](aicl-library-pack-0.5.0.json).
- [Native query and sequence boundaries](aicl-native-boundaries-0.5.0.json).

## What ran

| Actual execution | Evidence |
|---|---|
| LightGBM, XGBoost CPU, CatBoost | Each fitted 80 labelled examples and returned 80 finite classifier outputs |
| LambdaMART | LightGBM ranker fitted with real query groups and relevance labels |
| Hoeffding Tree, Adaptive Random Forest, Online Bagging | River models learned examples with native `learn_one` and scored the population |
| Half-Space Trees, ADWIN | River mass-tree anomaly scoring and adaptive-window stream updates executed |
| One-Class SVM, Robust Covariance | scikit-learn fitted the numeric reference population and returned native anomaly scores |
| HDBSCAN | Hierarchical density clustering returned cluster labels and outlier scores |
| HNSW | hnswlib built and queried its real neighbor index |
| CRF | sklearn-crfsuite fitted grouped sequences and returned state labels and native marginals |
| Sentence Transformer | Loaded locally generated safetensors and returned shared-encoder cosine scores |
| Siamese pair path | The same Sentence Transformer weights encoded both sides of each explicit pair; identical inputs had cosine 1 |
| Cross-encoder | Loaded a local scalar sequence head and scored joint text pairs |
| NER | Loaded a local token head and returned token labels/confidences |
| Sequence classifier | Loaded a local sequence head and returned class labels/confidences |

The four neural assets were **tiny seeded random BERT fixtures**, constructed in
a temporary directory and deleted after the probe. Their use establishes that
the local loading, safetensors, tokenization, inference and output contracts work.
It does **not** establish pretrained knowledge, multilingual understanding,
entity accuracy or financial interpretation quality. Those properties require
an actual separately accepted local model and relevant evaluation data. All four
adapters also rejected an overlong text before model inference, proving that
current evidence was not silently truncated.

## Tested versions and environment

The execution environment was Linux x64, CPython 3.12.16, GLIBC 2.41. Optional
dependencies were installed only in the private test environment; none were
added to the application's mandatory requirement list.

| Library | Version |
|---|---|
| NumPy | 2.3.5 |
| SciPy | 1.17.0 |
| scikit-learn | 1.8.0 |
| LightGBM | 4.7.0 |
| xgboost-cpu | 3.4.1 |
| CatBoost | 1.2.10 |
| River | 0.27.0 |
| HDBSCAN | 0.8.44 |
| hnswlib | 0.8.0 |
| sklearn-crfsuite / python-crfsuite | 0.5.0 / 0.9.12 |
| PyTorch CPU | 2.15.0+cpu |
| Sentence Transformers | 6.3.0 |
| Transformers | 5.27.0 |
| safetensors / tokenizers | 0.8.0 / 0.23.3 |

The probe exposed a real compatibility difference: Sentence Transformers 6 saves
its built-in classes under new module paths. The adapter now recognizes those
specific standard classes in addition to the legacy standard paths; arbitrary
custom module execution remains disabled.

## The installed-application dependency path

The pack builder took already installed LightGBM/scikit-learn and their exact
dependency closure. The resulting archive contained 3,149 regular files and
208,121,210 expanded bytes. Admission verified the archive hash, exact member
population, individual hashes, native image architecture, CPython ABI and local
receipt before returning any import path.

The clean baseline interpreter initially had no NumPy or LightGBM discoverable.
Using only the admitted pack roots, `LocalExecutor` started its separate worker,
fitted LightGBM on 80 synthetic labelled examples, restored its JSON replay state
and classified two unseen feature combinations. Their positive-class scores were
approximately 0.09791 and 0.90209, with labels `0` and `1` respectively. The parent
interpreter's import path and imported modules stayed unchanged, and the admitted
file population remained intact after native-library execution.

The probe then deliberately changed one admitted Python file. The pack became
invalid, `paths()` stopped returning it, and the existing worker was closed before
another execution request could use that pack.

This proves a real optional runtime path for an installed application, beyond
merely checking that a library name exists. It does not claim that this Linux
archive runs on Windows or ARM. Packs must be built for their actual target and
installed Python ABI; library availability differs by target.

## Reproduce the focused probes

The reusable verification program performs no downloads. Prepare the isolated
development environment with the intended versions, then run:

```sh
python scripts/verify_optional_ml.py adapters \
  --output docs/validation/aicl-optional-adapters-0.5.0.json
```

Build a library pack from the private installed environment as documented in
[the pack contract](../specs/aicl-library-packs.md). Switch to the application's
clean baseline Python, which must have neither NumPy nor LightGBM installed:

```sh
python scripts/verify_optional_ml.py pack \
  --archive /absolute/path/local-ml.gitml \
  --output docs/validation/aicl-library-pack-0.5.0.json
```

The owned focused algorithm suite passed 20 tests, including every bundled
adapter, unseen classifier combinations, learning updates, exact HMM marginals,
assignment/counting answers, prediction/utility separation and nested query/table
boundaries. A later focused native probe also fitted LambdaMART on eight queries
inside four audits, preserved numeric relevance order `1 < 2 < 10`, and fitted
CRF on twelve contiguous table sequences inside four audits. It ran only the two
changed native adapters:

```sh
python scripts/verify_optional_ml.py boundaries \
  --output docs/validation/aicl-native-boundaries-0.5.0.json
```

The library pack
suite passed 10 tests covering real subprocess import, mutation detection,
unchanged-file validation cache, malicious archive paths, links/special files,
wrong hashes, foreign ABI/native architecture and ambiguous metadata:

```sh
cd engine
python -B -m unittest discover -s tests -p test_intelligence_algorithms.py -v
python -B -m unittest discover -s tests -p test_ml_library_packs.py -v
```

These focused receipts complement the application integration, financial
regression, model lifecycle and native release checks. They do not replace them.
