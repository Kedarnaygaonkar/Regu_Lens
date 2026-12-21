"""Pydantic models for document relationships (supersession graph)."""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RelationshipType(str, Enum):
    AMENDS = "AMENDS"
    SUPERSEDES = "SUPERSEDES"
    PARTIALLY_AMENDS = "PARTIALLY_AMENDS"
    CONSOLIDATES = "CONSOLIDATES"
    REPLACES = "REPLACES"
    CLARIFIES = "CLARIFIES"
    REFERENCES = "REFERENCES"


class DocumentRelationship(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    relationship_id: str
    id: Optional[str] = None
    source_document_id: str
    target_document_id: str
    source_document: Optional[str] = None
    target_document: Optional[str] = None
    relationship_type: RelationshipType
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: List[str] = Field(default_factory=list)
    affected_sections: Optional[List[str]] = None
    effective_date: Optional[datetime] = None
    effective_from: Optional[datetime] = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def sync_aliases(self) -> "DocumentRelationship":
        if not self.id:
            self.id = self.relationship_id
        if not self.source_document:
            self.source_document = self.source_document_id
        if not self.target_document:
            self.target_document = self.target_document_id
        if self.effective_from is None and self.effective_date is not None:
            self.effective_from = self.effective_date
        elif self.effective_date is None and self.effective_from is not None:
            self.effective_date = self.effective_from
        return self


class DocumentRelationshipCreate(BaseModel):
    source_document_id: str = ""
    target_document_id: str = ""
    source_document: Optional[str] = None
    target_document: Optional[str] = None
    relationship_type: RelationshipType
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    evidence: List[str] = Field(default_factory=list)
    affected_sections: Optional[List[str]] = None
    effective_date: Optional[datetime] = None
    effective_from: Optional[datetime] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def sync_aliases(self) -> "DocumentRelationshipCreate":
        if not self.source_document_id and self.source_document:
            self.source_document_id = self.source_document
        if not self.target_document_id and self.target_document:
            self.target_document_id = self.target_document
        if self.effective_from is None and self.effective_date is not None:
            self.effective_from = self.effective_date
        elif self.effective_date is None and self.effective_from is not None:
            self.effective_date = self.effective_from
        return self
