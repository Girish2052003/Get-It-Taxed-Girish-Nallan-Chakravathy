"""Executable, capability-selected algorithms; importing this loads no ML library."""
from .supervised import NaiveBayes, Linear, Trees, QuantileRegression
from .retrieval import Retrieval, PairwiseRanker
from .relationships import StringSimilarity, FellegiSunter, Hungarian
from .unsupervised import IsolationForest, LocalOutlierFactor, Clustering, Associations
from .sequence import HiddenMarkov, Autoencoder
from .reliability import Temporal, Drift, Calibration
from .optimization import Bandit, LinUCB, ContentRecommendation, ActiveLearning, EnsembleSelection, BayesianOptimization
from .optional import Boosting, RiverOnline, RiverUnsupervised, SklearnAnomaly, HDBSCAN, HNSW, CRF, NeuralText
from .advanced import advanced_algorithms


def get_algorithms():
    """Return fresh adapters, with no network calls or automatic package installs."""
    return [
        NaiveBayes(), *(Linear(mode) for mode in ("sgd", "ftrl", "pa", "svm")),
        *(Trees(mode) for mode in ("decision_tree", "random_forest", "extra_trees")), QuantileRegression(),
        *(Retrieval(mode) for mode in ("bm25", "tfidf", "latent_semantic", "lsh", "minhash", "rrf")), PairwiseRanker(),
        StringSimilarity("levenshtein"), StringSimilarity("jaro_winkler"), FellegiSunter(), Hungarian(),
        IsolationForest(), LocalOutlierFactor(), *(Clustering(mode) for mode in ("kmeans", "dbscan", "gaussian_mixture")),
        Associations("apriori"), Associations("fp_growth"), HiddenMarkov(), Autoencoder(),
        *(Temporal(mode) for mode in ("cusum", "ewma", "change_point", "seasonal_decomposition")),
        Drift("ddm"), Drift("page_hinkley"),
        *(Calibration(mode) for mode in ("platt_scaling", "isotonic_regression", "conformal_prediction")),
        Bandit("thompson_sampling"), Bandit("ucb"), LinUCB(), ContentRecommendation(), ActiveLearning(), EnsembleSelection(), BayesianOptimization(),
        *(Boosting(mode) for mode in ("lightgbm", "xgboost", "catboost", "lambdamart")),
        *(RiverOnline(mode) for mode in ("hoeffding_tree", "adaptive_random_forest", "online_bagging")),
        RiverUnsupervised("half_space_trees"), RiverUnsupervised("adwin"),
        SklearnAnomaly("one_class_svm"), SklearnAnomaly("robust_covariance"), HDBSCAN(), HNSW(), CRF(),
        *(NeuralText(mode) for mode in ("sentence_transformer", "cross_encoder", "named_entity_recognition", "sequence_classifier")),
        *advanced_algorithms(),
    ]
