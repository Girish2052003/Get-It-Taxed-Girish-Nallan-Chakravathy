# The algorithms used by Get It Taxed learning

This is the algorithm part of the [0.5.0 learning contract](aicl-0.5.0.md).
The code is in `engine/getittaxed/intelligence/algorithms/`. The public list comes
from `get_algorithms()`. There are **63 executable adapters: 45 bundled adapters
and 18 adapters for optional local libraries**. An adapter is code that actually
fits or runs its named method. It is not a claim that a library or trained model
is installed on a user's computer.

## What works on a fresh installation

The 45 bundled adapters use the Python standard library already shipped inside
the application. They need no account, network, GPU, extra package installation
or paid API. Methods that work from current evidence can run immediately. A
classifier, learned ranker or personal preference model needs suitable approved
training examples first. The app must say that it needs more data; it must not
make up a trained model.

The original audit system remains responsible for money, source rows, current
requirements, independent checks and report publication. These algorithms return
advice and measurements. A close match is not permission to remove a transaction.
An unusual row is not proof of fraud. A probability is not a verified amount.
Floating-point arithmetic here is used for model scores, never for final money
calculations.

## Full mapping from the proposed architecture

| Proposed method | Executable adapter and what it does | Availability |
|---|---|---|
| Naive Bayes | `naive_bayes`: learned class/token counts with smoothing | Bundled; needs labels |
| Decision Trees | `decision_tree`: Gini splits and fitted leaf class counts | Bundled; needs labels |
| Random Forest | `random_forest`: bootstrap samples and random feature subsets at each split | Bundled; needs labels |
| Extra Trees | `extra_trees`: random feature subsets and random split thresholds | Bundled; needs labels |
| SVM | `linear_svm`: linear hinge-loss classifier trained by SGD | Bundled; needs labels |
| LightGBM | `lightgbm`: native LightGBM classifier fit and prediction | Optional library; needs labels |
| XGBoost | `xgboost`: native XGBoost classifier fit and prediction | Optional library; needs labels |
| CatBoost | `catboost`: native CatBoost classifier fit and prediction | Optional library; needs labels |
| CRF | `conditional_random_field`: linear-chain CRF over labelled row sequences | Optional sklearn-crfsuite; needs sequence labels |
| HMM | `hidden_markov`: learned starts, transitions and emissions, followed by Viterbi decoding | Bundled; needs sequence labels |
| Autoencoders | `autoencoder`: trained tanh bottleneck network and reconstruction errors | Bundled; can fit current numeric evidence |
| Sequence classifiers | `sequence_classifier`: local transformer sequence-classification head | Optional Transformers/PyTorch and local safetensors model |
| Sentence Transformers | `sentence_transformer`: local shared sentence encoder and cosine comparison | Optional Sentence Transformers/PyTorch and local safetensors model |
| Multilingual embeddings | Same sentence encoder with an admitted model that supports the required languages | Depends on the actual local model; not inferred from a library name |
| Siamese Networks | Same sentence encoder applies its shared weights to both inputs | Same local model requirement; not counted as another algorithm |
| Cross-encoders | `cross_encoder`: joint pair input to a local scalar relevance head | Optional Sentence Transformers/PyTorch and local safetensors model |
| NER | `named_entity_recognition`: local token classifier with entity labels and token scores | Optional Transformers/PyTorch and local safetensors model |
| Semantic corpus learning | `latent_semantic`: TF-IDF corpus fitted to orthogonal latent components | Bundled; useful without pretrained weights |
| BM25 | `bm25`: current document frequency and document-length normalization | Bundled; current corpus |
| TF-IDF | `tfidf`: current corpus term weights and cosine comparison | Bundled; current corpus |
| HNSW | `hnsw`: real hierarchical neighbor index over compatible numeric vectors | Optional hnswlib/NumPy; needs query vectors |
| LSH | `lsh`: seeded random-hyperplane hashes for cosine similarity | Bundled; current corpus |
| RRF | `rrf`: reciprocal-rank fusion; by default combines BM25 and TF-IDF | Bundled |
| LambdaMART | `lambdamart`: native LightGBM ranking with actual query groups | Optional LightGBM; needs grouped relevance labels |
| Learning-to-rank | `pairwise_ranker`: learned hinge loss between differently labelled items in the same group | Bundled; needs grouped relevance labels |
| Fellegi–Sunter | `fellegi_sunter`: learned match/nonmatch agreement likelihoods; labelled fitting or two-component EM | Bundled; comparison features or pairs |
| Jaro–Winkler | `jaro_winkler`: matching windows, transpositions and prefix adjustment | Bundled |
| Levenshtein | `levenshtein`: dynamic-programming edit distance, normalized for scoring | Bundled |
| MinHash | `minhash`: seeded token-set sketches estimating Jaccard similarity | Bundled |
| Hungarian Algorithm | `hungarian`: minimum-cost one-to-one assignment by augmenting paths | Bundled; cost matrix |
| Isolation Forest | `isolation_forest`: random isolation trees and normalized path lengths | Bundled; current numeric evidence |
| LOF | `local_outlier_factor`: neighbor reachability densities and density ratios | Bundled; current numeric evidence |
| Half-Space Trees | `half_space_trees`: River mass trees over normalized features | Optional River |
| One-Class SVM | `one_class_svm`: native kernel support-vector novelty model | Optional scikit-learn/NumPy |
| Robust Covariance | `robust_covariance`: minimum-covariance-determinant fit and Mahalanobis distance | Optional scikit-learn/NumPy |
| K-Means | `kmeans`: k-means++ starts and Lloyd updates | Bundled |
| DBSCAN | `dbscan`: density-connected groups and explicit noise | Bundled |
| HDBSCAN | `hdbscan`: native hierarchical density clustering and outlier scoring | Optional hdbscan/NumPy |
| GMM | `gaussian_mixture`: diagonal Gaussian mixture with expectation maximization | Bundled |
| Apriori | `apriori`: candidate generation, subset pruning and support counts | Bundled |
| FP-Growth | `fp_growth`: prefix trees, conditional paths and recursive itemset mining | Bundled |
| CUSUM | `cusum`: two-sided cumulative standardized deviations | Bundled; ordered measurements |
| Change-point detection | `change_point`: exact penalized least-squares dynamic programming within its budget | Bundled; ordered measurements |
| EWMA | `ewma`: exponentially weighted mean and innovation scores | Bundled; ordered measurements |
| Seasonal decomposition | `seasonal_decomposition`: moving-average trend, phase means and residuals | Bundled; at least two periods |
| Online SGD | `online_sgd`: fitted multiclass logistic weights, with previous-state updates | Bundled; labels |
| FTRL | `ftrl`: proximal updates with persistent gradient and squared-gradient accumulators | Bundled; labels |
| Hoeffding Trees | `hoeffding_tree`: River incremental tree | Optional River; labels |
| Adaptive Random Forest | `adaptive_random_forest`: River ensemble with per-tree drift behavior | Optional River; labels |
| Online Bagging | `online_bagging`: River resampled incremental tree ensemble | Optional River; labels |
| Passive-Aggressive Learning | `passive_aggressive`: loss-dependent updates to true and competing class margins | Bundled; labels |
| ADWIN | `adwin`: River adaptive-window drift detector | Optional River; ordered measurements |
| DDM | `ddm`: observed binary error-rate drift test | Bundled; verified error indicators |
| Page–Hinkley | `page_hinkley`: cumulative change from a running mean | Bundled; ordered measurements |
| Conformal Prediction | `conformal_prediction`: finite-sample quantile of independent calibration residuals | Bundled; calibration labels |
| Platt Scaling | `platt_scaling`: fitted sigmoid of held-out scores | Bundled; calibration labels |
| Isotonic Regression | `isotonic_regression`: pool-adjacent-violators monotone calibration | Bundled; calibration labels |
| Contextual Bandits | `contextual_bandit`: linear ridge reward model and uncertainty bound (LinUCB) | Bundled; measured feature/reward labels |
| Thompson Sampling | `thompson_sampling`: Beta reward posteriors and sampled candidate rewards | Bundled; can start with an explicit unobserved prior |
| UCB | `ucb`: observed arm rewards plus an exploration bound | Bundled; can start with explicitly unobserved arms |
| Content-based recommendation | `content_recommendation`: preference-weighted feature profile | Bundled; approved preference labels |
| Active Learning | `active_learning`: predictive entropy to request useful human labels | Bundled; class probabilities or a fitted classifier |
| Bayesian Optimization | `bayesian_optimization`: Gaussian-process posterior and expected improvement | Bundled; measured candidate rewards |
| Quantile Regression | `quantile_regression`: learned linear pinball loss | Bundled; observed numeric targets |
| Ensemble selection | `ensemble_selection`: greedy validation-loss selection of candidate predictions | Bundled; held-out predictions and labels |
| Adaptive workload prediction | Quantile regression applied to measured workload features and durations | Reuses the real fitted regression model; not another algorithm count |

## Shared input and output

All inputs and saved states are ordinary JSON. An item has `id`, `text` and a
`features` object. Features are finite numbers or categorical text. Text words can
also become count features. Feature names are ordered consistently. A trained
model stores its own feature names and scaling, so later scoring uses the same
meaning and scale.

Training examples have `x` (the feature mapping), `y` (the observed label or
target) and `group` (the audit/run identity). The learning service, not an
algorithm, decides whether the source of a label is trusted and whether groups
belong in training or holdout evaluation. Ranking uses larger relevance labels
for more useful candidates. Classifiers recognize the positive class `1`, `1.0`,
`True`, `relevant` or `accepted`; other multiclass results expose their predicted
label and all class scores. A returned class score is marked uncalibrated unless
it came from a fitted calibration method.

The outer audit group remains the holdout-isolation boundary. Within an audit,
ranking comparisons use `metadata.query_id` so candidates for different tasks
are not compared as if they answered the same query. LambdaMART orders numeric
relevance values numerically and uses their ordinal ranks as explicit gains.
Sequence labels use `metadata.sequence_id` for the table and
`metadata.sequence_position` for its physical row. HMM/CRF learning and evaluation
split at missing or nonconsecutive positions; sparse verified labels do not
invent transitions across unobserved rows or different tables. Generic examples
without these metadata fields retain their original audit-group behavior.

Extra payloads are explicit:

- `query`: text for retrieval.
- `pairs`: `[left_text, right_text]` or `{left, right}` entries.
- `matrix`: numeric rows; for Hungarian assignment these are **costs**.
- `values`: ordered numeric measurements. DDM requires binary error indicators.
- `transactions`: lists of item tokens for association mining.
- `rankings`: lists of item IDs or positions for RRF.
- `query_features`: a numeric query in the candidate vector space for HNSW.
- `probabilities`: normalized class probabilities for active-learning entropy.
- `goal: longest_ready_task_first`: tells duration regression that greater
  predicted duration has higher scheduling priority. This does not change task
  dependencies, deadlines, worker limits or financial output.

The result reports `status`, `scores`, `score_kind` and `higher_is_better`.
There may also be `labels`, `value` and `details`. Item scores align with input
items. A stream result aligns with its `values`; assignment costs align with the
returned assignment pairs; association scores align with transactions. The
caller must not treat one shape as another.

`target_kind` states how a fitted model can be evaluated. Classification exposes
labels and, where available, the complete `details.classes`/`class_scores`
distribution. Binary probabilities are not interchangeable with a multiclass
confidence or a sequence log-likelihood. HMM and CRF use `input_kind: sequence`;
their separate audit groups must remain separate during evaluation. HMM includes
forward/backward state marginals as well as its Viterbi path, and CRF supplies the
native library's state marginals.

Ranking scores require comparison within the same query/audit group. Bandits and
Bayesian optimization expose their expected reward under `predictions`, while
`scores` remains the exploration or acquisition utility. Active learning exposes
the fitted classifier distribution separately from entropy. Conformal prediction
has `target_kind: interval`, explicit intervals and alpha; its interval widths
are not point predictions. Temporal and drift statistics are diagnostic outputs,
so they are not promoted by an unrelated classification loss.

Active learning has `purpose: label_acquisition`. Its entropy scores prioritize
uncertain examples for a person to review; they do not measure how useful a
desktop action is. The orchestrator selects this purpose only when the request
explicitly uses `goal: request_authorized_labels`, and a label-acquisition request
selects only adapters with that purpose. The desktop review-decisions flow uses
this goal to request approved feedback. No uncertainty score creates a label,
approves a financial conclusion or performs an action on the user's behalf.

## Bounds and configuration

The caller supplies configuration with per-algorithm overrides already applied.
These are resource defaults, not company names, audit thresholds or source
schemas. Examples include `max_items`, `max_samples`, `max_features`, `epochs`,
`seed`, `n_trees`, `max_depth`, `neighbors`, `clusters`, `epsilon`, `min_support`,
`max_pattern_length`, `period`, `alpha` and `quantile`. Invalid or excessive inputs
fail explicitly. No source rows are silently removed to meet an ML budget.
The worker also enforces an outer deadline; quadratic/cubic methods have smaller
explicit data limits. An unavailable or failed method leaves the ordinary audit
path available.

Local neural text is measured against both the configured token limit and the
actual model/tokenizer limit. An overlong current input causes abstention; the
adapter does not silently truncate it. Direct Sentence Transformer `pairs` use
the same local weights for both texts and return `shared_encoder_pair_cosine`.

For training, `previous` permits real state updates for online SGD, FTRL,
passive-aggressive models, Naive Bayes, bandits and preference profiles. Batch
models fit the supplied replay population. The learning service must prevent
duplicate feedback from being learned twice. Its model/data versions must
invalidate incompatible feature contracts.

## Optional library and model rules

The [offline library-pack contract](aicl-library-packs.md) covers building,
admitting and using optional dependencies outside the signed application.

Optional adapters check their known library names and, where required, an
explicit absolute local model directory. They never run pip, request a model from
the internet, use a remote model name, enable `trust_remote_code`, or write into
the signed application payload. Neural loads require local safetensors weights.
The model directory rejects links and can verify an exact file/hash population.
An unpinned local directory is marked `locally_provided_unpinned`; its presence
does not establish publisher trust or model quality.

Optional fitted libraries use bounded JSON example replay to reconstruct their
models. The actual native library fits and predicts; no pickle or joblib model
is imported. Reconstruction adds fitting cost, which remains visible in measured
latency and may make a bundled algorithm preferable. This is a safe portable
state format, not a claim of zero-cost large-model loading.

Multilingual quality depends on the admitted model and the languages actually
tested. A Siamese/shared sentence encoder and a cross-encoder are different
execution paths. NER returns token labels and scores, not verified legal company
identities. New neural model assets require their own measured acceptance.

## What the tests establish

`engine/tests/test_intelligence_algorithms.py` executes every bundled adapter.
The tests also check unseen classifier combinations, changed online feedback,
JSON restart state, useful retrieval ordering, within-group ranking constraints,
known edit distances and optimal assignments, separated anomalies, cluster
membership, exact association counts, stationary/changed streams, calibration
quantiles, learned arm rewards, unseen workload predictions and blocked invalid
inputs. These are synthetic mathematical and behavioral checks. They do not prove
all future client audits correct.

Conformal intervals specifically require independent calibration and suitable
exchangeability assumptions. Too few calibration samples produce abstention.
Drift may invalidate the coverage assumption. Model promotion and rollback remain
separate end-to-end gates in the learning service.

## Implementation references

- [scikit-learn installation and supported environment guidance](https://scikit-learn.org/stable/install.html).
- [Trees, forests and ensembles](https://scikit-learn.org/stable/modules/ensemble.html).
- [HMM model and Viterbi/EM definitions](https://hmmlearn.readthedocs.io/en/stable/tutorial.html).
- [CRF fitting and sequence features](https://sklearn-crfsuite.readthedocs.io/en/latest/tutorial.html).
- [LightGBM ranking with groups](https://lightgbm.readthedocs.io/en/stable/pythonapi/lightgbm.LGBMRanker.html).
- [River half-space trees](https://riverml.xyz/latest/api/anomaly/HalfSpaceTrees/),
  [adaptive random forest](https://riverml.xyz/latest/api/forest/ARFClassifier/),
  [ADWIN](https://riverml.xyz/latest/api/drift/ADWIN/), and
  [FTRL-Proximal](https://riverml.xyz/latest/api/optim/FTRLProximal/).
- [Local cross-encoder loading and remote-code controls](https://www.sbert.net/docs/package_reference/cross_encoder/model.html).
