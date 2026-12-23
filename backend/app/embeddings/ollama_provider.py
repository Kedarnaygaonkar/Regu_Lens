"""Local Ollama embedding provider for ReguLens."""
from __future__ import annotations

import logging
from typing import List


from app.embeddings.base import EmbeddingProvider

logger = logging.getLogger(__name__)


class OllamaEmbeddingProvider(EmbeddingProvider):
    """
    Calls a local Ollama server (default http://localhost:11434) for embeddings.
    Works with models like `nomic-embed-text`, `mxbai-embed-large`, `bge-m3`.
    """

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "nomic-embed-text",
        dimensions: int = 768,
        timeout: float = 30.0,
    ):
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._dims = dimensions or 768
        self._timeout = timeout

    @property
    def model_name(self) -> str:
        return f"ollama:{self._model}"

    @property
    def dimensions(self) -> int:
        return self._dims

    def embed_texts(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []

        def _call_batch():
            # Newer Ollama versions support /api/embed with batch input
            import httpx
            with httpx.Client(timeout=self._timeout) as client:
                resp = client.post(
                    f"{self._base_url}/api/embed",
                    json={"model": self._model, "input": [t.strip() or " " for t in texts]},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    embs = data.get("embeddings", [])
                    if embs:
                        self._dims = len(embs[0])
                        return embs
                # Fallback to legacy single /api/embeddings
                results = []
                for t in texts:
                    r = client.post(
                        f"{self._base_url}/api/embeddings",
                        json={"model": self._model, "prompt": t.strip() or " "},
                    )
                    r.raise_for_status()
                    vec = r.json()["embedding"]
                    self._dims = len(vec)
                    results.append(vec)
                return results

        return self._retry(_call_batch, max_attempts=2, delay=0.5)

    def embed_query(self, query: str) -> List[float]:
        return self.embed_texts([query])[0]
