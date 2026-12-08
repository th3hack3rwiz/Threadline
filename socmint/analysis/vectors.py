"""Text vectors for clustering and similarity.

Primary: bge-m3 embeddings via Ollama (multilingual; Arabic and English land in the same space).
Fallback: TF-IDF over word 1-2 grams + character 3-5 grams. The fallback is deterministic and
works offline, but it cannot match the same idea expressed in two different languages.
"""
from __future__ import annotations

import hashlib
import re

import numpy as np
from scipy.sparse import hstack
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize as l2norm

from .. import textutil
from ..llm import LLMGateway


def tfidf_matrix(texts: list[str]):
    clean = [textutil.normalize(t) for t in texts]
    word = TfidfVectorizer(analyzer="word", token_pattern=r"(?u)[\w؀-ۿ%]{2,}", ngram_range=(1, 2),
                           stop_words=list(textutil.STOPWORDS), sublinear_tf=True, min_df=1)
    char = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True, min_df=1, max_features=60000)
    try:
        W = word.fit_transform(clean)
    except ValueError:  # empty vocabulary
        W = None
    C = char.fit_transform(clean)
    M = hstack([W * 0.6, C * 0.8]).tocsr() if W is not None else C
    return l2norm(M)


def _cache_path(cache_key: str, model: str):
    from ..config import settings
    safe = re.sub(r"[^\w.-]+", "_", model)
    return settings.data_dir / "vector_cache" / f"{cache_key}_{safe}.npz"


def text_vectors(texts: list[str], llm: LLMGateway | None, cache_key: str | None = None):
    """Returns (L2-normalised matrix - dense ndarray or sparse CSR - , method label).

    With cache_key, embeddings are kept on disk per text fingerprint (sha1) and embedding model, so a re-analysis or
    re-check of the same records embeds only new or changed texts (minutes -> seconds)."""
    if llm is not None:
        model = llm.status()["embedding_model"]
        cached: dict[str, np.ndarray] = {}
        path = _cache_path(cache_key, model) if cache_key else None
        keys = [hashlib.sha1(t.encode("utf-8", "ignore")).hexdigest() for t in texts]
        if path is not None and path.exists():
            try:
                with np.load(path, allow_pickle=False) as z:          # closed at once (Windows file lock)
                    cached = dict(zip(z["keys"].tolist(), np.array(z["X"])))
            except (OSError, ValueError, KeyError):
                cached = {}
        missing = [i for i, k in enumerate(keys) if k not in cached]
        emb = llm.embed([texts[i] for i in missing]) if missing else np.zeros((0, 1), dtype=np.float32)
        if emb is not None and len(emb) == len(missing):
            for i, row in zip(missing, emb):
                cached[keys[i]] = np.asarray(row, dtype=np.float32)
            X = np.vstack([cached[k] for k in keys]).astype(np.float32)
            if path is not None and missing:
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_suffix(".tmp.npz")
                np.savez(tmp, keys=np.array(keys), X=X)
                tmp.replace(path)
            return X, f"embeddings:{model}"
    return tfidf_matrix(texts), "tfidf:word1-2+char3-5"


def sim_matrix(X, Y=None) -> np.ndarray:
    """Dense cosine-similarity matrix for L2-normalised rows (dense or sparse input)."""
    S = X @ (X if Y is None else Y).T
    S = S.toarray() if hasattr(S, "toarray") else np.asarray(S)
    return np.clip(S.astype(np.float32), -1, 1)


def centroid(X, idx) -> np.ndarray:
    c = np.asarray(X[idx].mean(axis=0)).ravel()
    n = np.linalg.norm(c)
    return c / n if n else c
