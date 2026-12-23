"""Pydantic models for queries and RAG answers."""
from __future__ import annotations

from datetime import datetime, date
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import field_validator, BaseModel, Field


class AnswerStatus(str, Enum):
    CURRENT = "CURRENT"
    HISTORICAL = "HISTORICAL"
    CONFLICTING = "CONFLICTING"
    GUIDANCE = "GUIDANCE"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class Citation(BaseModel):
    document_id: str
    title: str
    doc_title: Optional[str] = None
    issuer: Optional[str] = None
    source_type: Optional[str] = None
    binding_status: Optional[str] = None
    source_url: Optional[str] = None
    section: Optional[str] = None
    clause: Optional[str] = None
    page: Optional[int] = None
    chunk_id: Optional[str] = None
    effective_date: Optional[datetime] = None
    document_status: Optional[str] = None
    claim_supported: str
    text_excerpt: Optional[str] = None
    exact_snippet: Optional[str] = None
    confidence: float = 0.0


class SupersessionNote(BaseModel):
    references: List[str] = Field(default_factory=list)
    description: str
    source_document_id: Optional[str] = None
    target_document_id: Optional[str] = None
    relationship_type: Optional[str] = None
    effective_date: Optional[datetime] = None
    effective_from: Optional[datetime] = None


class EvidenceNode(BaseModel):
    """A node in the evidence graph."""
    node_id: str
    node_type: str  # "document", "section", "chunk", "claim", "question", "subquery", "answer"
    label: str
    document_id: Optional[str] = None
    section_number: Optional[str] = None
    page: Optional[int] = None
    text: Optional[str] = None


class EvidenceGraph(BaseModel):
    nodes: List[EvidenceNode] = Field(default_factory=list)
    edges: List[Dict[str, Any]] = Field(default_factory=list)


class RetrievalRequest(BaseModel):
    as_of: Optional[date] = None
    filters: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("filters")
    @classmethod
    def valid_filters(cls, filters):
        for k, value in filters.items():
            if k.startswith("_") or not isinstance(value, (int, str)):
                raise ValueError("Expected named scalar search filters")
            if k in ("as_of", "from_date", "to_date"):
                date.fromisoformat(str(value))
            if k == "year":
                date(int(value), 12, 31)
        return filters


class QueryRequest(RetrievalRequest):
    query: str = Field(min_length=1, max_length=4096)
    top_k: int = Field(default=10, ge=1, le=50)
    use_hybrid: bool = True
    include_superseded: bool = False


class SearchResponse(BaseModel):
    query: str
    results: List[Dict[str, Any]]
    total: int
    latency_ms: float


class AskRequest(RetrievalRequest):
    question: str = Field(min_length=1, max_length=4096)
    document_id: Optional[str] = None  # Scope RAG to a single document (used on /documents/[id])
    top_k: int = Field(default=10, ge=1, le=50)
    include_superseded: bool = False
    use_cross_document_reasoning: bool = True


class AskResponse(BaseModel):
    question: str
    answer: str
    status: AnswerStatus
    confidence: float = 0.0
    abstained: bool = False
    abstention_reason: Optional[str] = None
    document_id_filter: Optional[str] = None
    drift_warnings: List[str] = Field(default_factory=list)
    citations: List[Citation] = Field(default_factory=list)
    evidence: List[Dict[str, Any]] = Field(default_factory=list)
    related_documents: List[Dict[str, Any]] = Field(default_factory=list)
    supersession_notes: List[SupersessionNote] = Field(default_factory=list)
    evidence_graph: Optional[EvidenceGraph] = None
    latency_ms: float = 0.0
    retrieved_chunk_ids: List[str] = Field(default_factory=list)
    generation_mode: str = "local_extractive"


class QueryLog(BaseModel):
    query: str
    retrieved_chunks: List[str] = Field(default_factory=list)
    retrieved_documents: List[str] = Field(default_factory=list)
    answer: Optional[str] = None
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    confidence: float = 0.0
    abstained: bool = False
    latency: float = 0.0
    created_at: datetime = Field(default_factory=datetime.utcnow)
