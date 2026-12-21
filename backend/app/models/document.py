"""Pydantic models for ReguLens documents — aligned with Multi-Document Chunking at Scale spec."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DocumentStatus(str, Enum):
    CURRENT = "CURRENT"
    SUPERSEDED = "SUPERSEDED"
    PARTIALLY_SUPERSEDED = "PARTIALLY_SUPERSEDED"
    AMENDED = "AMENDED"
    GUIDANCE = "GUIDANCE"
    HISTORICAL = "HISTORICAL"
    UNKNOWN = "UNKNOWN"


class DocumentType(str, Enum):
    CIRCULAR = "CIRCULAR"
    MASTER_DIRECTION = "MASTER_DIRECTION"
    NOTIFICATION = "NOTIFICATION"
    ANNUAL_REPORT = "ANNUAL_REPORT"
    POLICY_DOCUMENT = "POLICY_DOCUMENT"
    AMENDMENT = "AMENDMENT"
    SEBI_CIRCULAR = "SEBI_CIRCULAR"
    BROCHURE = "BROCHURE"
    POSTER = "POSTER"
    FAQ = "FAQ"
    TERMS = "TERMS"
    PRODUCT_TERMS = "PRODUCT_TERMS"
    OTHER = "OTHER"


class SourceType(str, Enum):
    BROCHURE = "brochure"
    POSTER = "poster"
    MASTER_DIRECTION = "master_direction"
    CIRCULAR = "circular"
    AMENDMENT = "amendment"
    SEBI_CIRCULAR = "sebi_circular"
    ANNUAL_REPORT = "annual_report"
    POLICY = "policy"
    PRODUCT_TERMS = "product_terms"


class BindingStatus(str, Enum):
    BINDING = "binding"
    NON_BINDING_GUIDANCE = "non_binding_guidance"
    UNKNOWN = "unknown"


_NON_BINDING_SOURCES = {
    SourceType.BROCHURE.value,
    SourceType.POSTER.value,
    SourceType.ANNUAL_REPORT.value,
}
_BINDING_SOURCES = {
    SourceType.MASTER_DIRECTION.value,
    SourceType.CIRCULAR.value,
    SourceType.AMENDMENT.value,
    SourceType.SEBI_CIRCULAR.value,
    SourceType.POLICY.value,
    SourceType.PRODUCT_TERMS.value,
}


def infer_source_and_binding(
    document_type: DocumentType,
    source_type: Optional[str] = None,
    binding_status: Optional[str] = None,
) -> Tuple[str, str]:
    """Infer canonical source_type and binding_status from document_type."""
    type_to_source = {
        DocumentType.BROCHURE: SourceType.BROCHURE.value,
        DocumentType.POSTER: SourceType.POSTER.value,
        DocumentType.MASTER_DIRECTION: SourceType.MASTER_DIRECTION.value,
        DocumentType.CIRCULAR: SourceType.CIRCULAR.value,
        DocumentType.AMENDMENT: SourceType.AMENDMENT.value,
        DocumentType.SEBI_CIRCULAR: SourceType.SEBI_CIRCULAR.value,
        DocumentType.NOTIFICATION: SourceType.CIRCULAR.value,
        DocumentType.ANNUAL_REPORT: SourceType.ANNUAL_REPORT.value,
        DocumentType.POLICY_DOCUMENT: SourceType.POLICY.value,
        DocumentType.TERMS: SourceType.PRODUCT_TERMS.value,
        DocumentType.PRODUCT_TERMS: SourceType.PRODUCT_TERMS.value,
        DocumentType.FAQ: SourceType.BROCHURE.value,
    }
    resolved_source = (source_type or "").strip().lower() or type_to_source.get(
        document_type, SourceType.CIRCULAR.value
    )
    if resolved_source not in {s.value for s in SourceType}:
        resolved_source = type_to_source.get(document_type, SourceType.CIRCULAR.value)

    if binding_status and binding_status.strip().lower() in {b.value for b in BindingStatus}:
        resolved_binding = binding_status.strip().lower()
    elif resolved_source in _NON_BINDING_SOURCES:
        resolved_binding = BindingStatus.NON_BINDING_GUIDANCE.value
    elif resolved_source in _BINDING_SOURCES:
        resolved_binding = BindingStatus.BINDING.value
    else:
        resolved_binding = BindingStatus.UNKNOWN.value

    return resolved_source, resolved_binding


class DocumentCreate(BaseModel):
    title: str
    issuer: str
    source: Optional[str] = None
    document_type: DocumentType = DocumentType.OTHER
    source_type: Optional[str] = None
    binding_status: Optional[str] = None
    source_url: Optional[str] = None
    original_filename: str
    publication_date: Optional[datetime] = None
    effective_date: Optional[datetime] = None
    version: Optional[str] = None
    status: DocumentStatus = DocumentStatus.UNKNOWN
    supersedes_document_id: Optional[str] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)


class DocumentModel(DocumentCreate):
    model_config = ConfigDict(populate_by_name=True)

    document_id: str
    id: Optional[str] = None
    doc_title: Optional[str] = None
    summary: Optional[str] = None
    file_path: Optional[str] = None
    content_hash: str
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)

    @model_validator(mode="after")
    def sync_aliases(self) -> "DocumentModel":
        if not self.id:
            self.id = self.document_id
        if not self.doc_title:
            self.doc_title = self.title
        if not self.source:
            self.source = self.source_type or self.source_url or self.original_filename
        return self


class DocumentResponse(DocumentModel):
    section_count: int = 0
    chunk_count: int = 0
