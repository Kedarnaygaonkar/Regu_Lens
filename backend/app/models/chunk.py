"""Pydantic models for text chunks with embeddings and deduplication provenance."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChunkType(str, Enum):
    TEXT = "TEXT"
    PROSE = "prose"
    TABLE = "table"
    FOOTNOTE = "footnote"
    DEFINITION = "definition"
    LIST = "LIST"
    HEADING = "HEADING"
    REFERENCE = "REFERENCE"
    ANNEXURE = "ANNEXURE"


class ChunkModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    chunk_id: str
    id: Optional[str] = None
    document_id: str
    section_id: Optional[str] = None
    chunk_index: int
    text: str
    chunk_text: Optional[str] = None
    embedding: Optional[List[float]] = None
    embedding_model: Optional[str] = None
    embedding_version: Optional[str] = None
    page_number: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    section_number: Optional[str] = None
    section_title: Optional[str] = None
    parent_section: Optional[str] = None
    content_hash: str
    hash: Optional[str] = None
    canonical_chunk_id: Optional[str] = None
    provenance_refs: List[Dict[str, Any]] = Field(default_factory=list)
    chunk_type: ChunkType = ChunkType.PROSE
    document_status: str = "UNKNOWN"
    effective_date: Optional[datetime] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.utcnow)

    @model_validator(mode="after")
    def sync_aliases(self) -> "ChunkModel":
        if not self.id:
            self.id = self.chunk_id
        if not self.chunk_text:
            self.chunk_text = self.text
        if not self.hash:
            self.hash = self.content_hash
        if not self.canonical_chunk_id:
            self.canonical_chunk_id = self.chunk_id
        if self.page_number is None and self.page_start is not None:
            self.page_number = self.page_start
        elif self.page_start is None and self.page_number is not None:
            self.page_start = self.page_number
        return self


class ChunkResponse(BaseModel):
    """Chunk returned during retrieval — includes relevance score & provenance."""
    chunk_id: str
    document_id: str
    document_title: Optional[str] = None
    section_number: Optional[str] = None
    section_title: Optional[str] = None
    text: str
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    page_number: Optional[int] = None
    chunk_type: str = "prose"
    canonical_chunk_id: Optional[str] = None
    provenance_refs: List[Dict[str, Any]] = Field(default_factory=list)
    document_status: str
    effective_date: Optional[datetime] = None
    score: float = 0.0
    score_type: str = "vector"
    metadata: Dict[str, Any] = Field(default_factory=dict)
