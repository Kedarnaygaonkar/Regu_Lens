"""
ReguLens Configuration
Loads and validates all environment variables at startup.
"""
from __future__ import annotations

import os
import warnings
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Look for .env in backend/ first, then repository root
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ENV_FILES = tuple(
    str(p) for p in (_REPO_ROOT / ".env", _BACKEND_DIR / ".env") if p.exists()
) or (".env",)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # MongoDB / Storage
    mongodb_uri: str = "mongodb://127.0.0.1:27017"
    mongodb_database: str = "ReguLens"
    storage_backend: Literal["mongodb", "mongomock"] = "mongodb"

    # Embedding
    embedding_provider: Literal["openai", "gemini", "cohere", "ollama", "local"] = "local"
    embedding_model: str = "models/gemini-embedding-001"
    embedding_dimensions: int = 384
    embedding_api_key: str = ""

    # LLM
    llm_provider: Literal["openai", "gemini", "anthropic", "ollama", "local_extractive"] = "local_extractive"
    llm_model: str = "gemini-2.5-flash"
    llm_api_key: str = ""

    # Local Ollama (configurable alongside API keys)
    ollama_base_url: str = "http://localhost:11434"
    ollama_embed_model: str = "nomic-embed-text"
    ollama_llm_model: str = "llama3.2"

    # OCR
    tesseract_cmd: str = ""

    # API
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    debug: bool = True

    # Chunking
    naive_chunk_size: int = 500
    naive_chunk_overlap: int = 100
    structure_aware_max_chunk_size: int = 1024

    # Citation / Grounding
    citation_min_score: float = 0.22

    # Directories
    upload_dir: str = "uploads"
    rbi_raw_dir: str = str(_REPO_ROOT / "data" / "rbi_raw")
    rbi_eval_dir: str = str(_REPO_ROOT / "data" / "rbi_eval")
    exports_dir: str = str(_REPO_ROOT / "data" / "exports")

    @field_validator("mongodb_uri")
    @classmethod
    def validate_mongo_uri(cls, v: str) -> str:
        if v and v.startswith("mongodb+srv://<user>"):
            warnings.warn(
                "MONGODB_URI still contains placeholder credentials; "
                "set a real URI or STORAGE_BACKEND=mongomock."
            )
        return v or "mongodb://127.0.0.1:27017"

    @model_validator(mode="after")
    def validate_api_keys(self) -> "Settings":
        if not self.embedding_api_key and self.embedding_provider in ("openai", "gemini", "cohere"):
            warnings.warn(
                f"EMBEDDING_API_KEY is empty (provider={self.embedding_provider}). "
                "Embedding calls will fail unless you switch to 'ollama' or 'local'."
            )
        if not self.llm_api_key and self.llm_provider in ("openai", "gemini", "anthropic"):
            warnings.warn(
                f"LLM_API_KEY is empty (provider={self.llm_provider}). "
                "Falling back to citation-locked local synthesis unless you switch to 'ollama' or 'local_extractive'."
            )
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
