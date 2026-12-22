"""Embedding abstraction. Local by default.

Backends:
  * sentence-transformers (if installed)  -> real semantic embeddings
  * hashing (always available)            -> deterministic lexical-semantic hashing embedder
The active backend name is stored with every vector so mixed vectors are never compared.
"""
from __future__ import annotations

import hashlib
import math
import re
from functools import lru_cache
from typing import Protocol, Sequence

from ..config import get_settings

HASH_DIM = 384
_STOP = set("a an the and or of to in on for with at by from is are was were be been this that as it its into our "
            "their your you we they will can able strong good etc using use used".split())


class Embedder(Protocol):
    name: str

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class HashingEmbedder:
    """Signed feature hashing over unigrams + bigrams, L2-normalised. Not a neural model:
    similarity reflects shared vocabulary, which is why matching never relies on it alone."""

    name = "hashing-384"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._one(t) for t in texts]

    def _one(self, text: str) -> list[float]:
        toks = [t for t in re.findall(r"[a-z0-9+#.]+", text.lower()) if t not in _STOP and len(t) > 1]
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
        vec = [0.0] * HASH_DIM
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            idx = h % HASH_DIM
            sign = 1.0 if (h >> 63) & 1 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]


class SentenceTransformerEmbedder:
    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer  # type: ignore

        self._model = SentenceTransformer(model_name)
        self.name = model_name

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [list(map(float, v)) for v in self._model.encode(list(texts), normalize_embeddings=True)]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    backend = s.embedding_backend.lower()
    if backend in ("auto", "sentence-transformers"):
        try:
            return SentenceTransformerEmbedder(s.embedding_model)
        except Exception:
            if backend == "sentence-transformers":
                raise
    return HashingEmbedder()


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
