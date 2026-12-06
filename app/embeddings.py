"""Turns text into embedding vectors.

The same model must embed both documents and queries; vectors from different
models live in different "spaces" and can't be compared.
"""

from functools import lru_cache

import numpy as np
from sentence_transformers import SentenceTransformer

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
EMBEDDING_DIM = 384  # must match the vector(384) column in the database


@lru_cache(maxsize=1)
def get_model() -> SentenceTransformer:
    """Load the model once and reuse it (loading takes a few seconds)."""
    return SentenceTransformer(MODEL_NAME)


def embed_texts(texts: list[str]) -> np.ndarray:
    """Embed many texts at once. Returns an array of shape (len(texts), 384).

    normalize_embeddings=True scales every vector to length 1. Then cosine
    similarity and dot product give the same ranking, and distances are
    comparable across documents of different lengths.
    """
    vectors = get_model().encode(texts, normalize_embeddings=True)
    assert vectors.shape[1] == EMBEDDING_DIM, f"expected {EMBEDDING_DIM} dims, got {vectors.shape[1]}"
    return vectors


def embed_text(text: str) -> np.ndarray:
    """Embed a single text (e.g. a user's question). Returns shape (384,)."""
    return embed_texts([text])[0]
