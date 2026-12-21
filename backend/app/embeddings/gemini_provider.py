"""Google Gemini embedding provider and local deterministic embedding provider."""
from __future__ import annotations

import hashlib
import logging
import re
from typing import List

from app.embeddings.base import EmbeddingProvider

logger = logging.getLogger(__name__)

GEMINI_BATCH_SIZE = 100
_TOKEN_RE = re.compile(r"[a-z0-9₹%./-]+")


class GeminiEmbeddingProvider(EmbeddingProvider):
    """
    Google Gemini embedding provider.
    Uses models/gemini-embedding-001 (3072 dimensions) or other specified Gemini embedding model.
    """

    def __init__(self, api_key: str, model: str = "models/gemini-embedding-001", dimensions: int = 3072):
        try:
            import google.generativeai as genai
        except ImportError:
            raise ImportError("google-generativeai package not installed.")

        genai.configure(api_key=api_key)
        self._genai = genai
        self._model = model
        self._dims = dimensions or 3072

    @property
    def model_name(self) -> str:
        return self._model

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        all_embeddings = []
        for i in range(0, len(texts), GEMINI_BATCH_SIZE):
            batch = texts[i : i + GEMINI_BATCH_SIZE]

            def _call(b=batch):
                result = self._genai.embed_content(
                    model=self._model,
                    content=b,
                    task_type="retrieval_document",
                )
                return result["embedding"]

            embeddings = self._retry(_call)
            if embeddings and isinstance(embeddings[0], float):
                all_embeddings.append(embeddings)
            else:
                all_embeddings.extend(embeddings)

        return all_embeddings

    def embed_query(self, query: str) -> List[float]:
        def _call():
            result = self._genai.embed_content(
                model=self._model,
                content=query,
                task_type="retrieval_query",
            )
            return result["embedding"]

        return self._retry(_call)


class LocalMockEmbeddingProvider(EmbeddingProvider):
    """
    Deterministic, zero-dependency local embedding provider using signed
    word + character n-gram feature hashing with L2 normalization.

    Preserves meaningful lexical/subword similarity for local retrieval and tests
    without requiring external API keys.
    """

    def __init__(self, dimensions: int = 384):
        import numpy as np
        self._dims = max(16, int(dimensions or 384))
        self._np = np

    @property
    def model_name(self) -> str:
        return "mock-embedding-v1"

    @property
    def dimensions(self) -> int:
        return self._dims

    def _hash_feature(self, feat: str) -> tuple[int, float]:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        val = int.from_bytes(digest, "little", signed=False)
        idx = val % self._dims
        sign = 1.0 if (val >> 63) == 0 else -1.0
        return idx, sign

    def _embed_single(self, text: str) -> List[float]:
        vec = self._np.zeros(self._dims, dtype=self._np.float32)
        lowered = (text or "").lower().strip()
        tokens = _TOKEN_RE.findall(lowered)

        if not tokens:
            # Deterministic fallback unit vector
            idx, sign = self._hash_feature(lowered or "empty")
            vec[idx] = sign
            return vec.tolist()

        # Unigrams (weighted higher)
        for tok in tokens:
            if len(tok) < 2 and not tok.isdigit():
                continue
            idx, sign = self._hash_feature(f"w:{tok}")
            vec[idx] += sign * 2.0
            # Character 3-grams for morphological/acronym resilience (e.g. KYC, V-CIP, penal/penalty)
            padded = f"<{tok}>"
            if len(padded) >= 4:
                for i in range(len(padded) - 2):
                    g = padded[i : i + 3]
                    g_idx, g_sign = self._hash_feature(f"c:{g}")
                    vec[g_idx] += g_sign * 0.4

        # Bigrams for phrases (e.g., "penal charges", "key facts", "zero liability")
        for i in range(len(tokens) - 1):
            bg = f"b:{tokens[i]}_{tokens[i + 1]}"
            b_idx, b_sign = self._hash_feature(bg)
            vec[b_idx] += b_sign * 1.2

        norm = float(self._np.linalg.norm(vec))
        if norm > 1e-9:
            vec = vec / norm
        else:
            vec[0] = 1.0
        return vec.tolist()

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        return [self._embed_single(text) for text in texts]

    def embed_query(self, query: str) -> List[float]:
        return self._embed_single(query)
