"""Embeddings package — factory and providers."""
from app.embeddings.base import EmbeddingProvider
from app.embeddings.openai_provider import OpenAIEmbeddingProvider
from app.embeddings.gemini_provider import GeminiEmbeddingProvider, LocalMockEmbeddingProvider
from app.embeddings.ollama_provider import OllamaEmbeddingProvider


def get_embedding_provider(
    provider: str = "local",
    api_key: str = "",
    model: str = "",
    dimensions: int = 384,
    ollama_base_url: str = "http://localhost:11434",
) -> EmbeddingProvider:
    """
    Factory function to create the configured embedding provider.

    Args:
        provider: "openai" | "gemini" | "ollama" | "local"
        api_key: API key (not needed for "ollama" or "local")
        model: Model name override
        dimensions: Dimensions (used for "gemini" / "local" / fallback)
        ollama_base_url: Base URL for local Ollama server
    """
    provider = (provider or "local").lower().strip()

    if provider == "openai":
        m = model or "text-embedding-3-small"
        return OpenAIEmbeddingProvider(api_key=api_key, model=m)
    elif provider == "gemini":
        m = model or "models/gemini-embedding-001"
        dims = dimensions if dimensions and dimensions != 1536 else 3072
        return GeminiEmbeddingProvider(api_key=api_key, model=m, dimensions=dims)
    elif provider == "ollama":
        m = model or "nomic-embed-text"
        return OllamaEmbeddingProvider(base_url=ollama_base_url, model=m, dimensions=dimensions or 768)
    elif provider == "local":
        return LocalMockEmbeddingProvider(dimensions=dimensions or 384)
    else:
        raise ValueError(
            f"Unknown embedding provider: {provider!r}. Choose from: openai, gemini, ollama, local"
        )


def get_configured_embedding_provider() -> EmbeddingProvider | None:
    """Build embedding provider from Settings, falling back cleanly if unavailable."""
    from app.config import get_settings

    settings = get_settings()
    try:
        provider = settings.embedding_provider.lower().strip()
        if provider == "ollama":
            return get_embedding_provider(
                provider="ollama",
                model=settings.ollama_embed_model,
                dimensions=settings.embedding_dimensions,
                ollama_base_url=settings.ollama_base_url,
            )
        if provider in ("openai", "gemini") and not settings.embedding_api_key:
            return get_embedding_provider(provider="local", dimensions=settings.embedding_dimensions)
        return get_embedding_provider(
            provider=provider,
            api_key=settings.embedding_api_key,
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            ollama_base_url=settings.ollama_base_url,
        )
    except Exception:
        return None


__all__ = [
    "EmbeddingProvider",
    "OpenAIEmbeddingProvider",
    "GeminiEmbeddingProvider",
    "OllamaEmbeddingProvider",
    "LocalMockEmbeddingProvider",
    "get_embedding_provider",
    "get_configured_embedding_provider",
]
