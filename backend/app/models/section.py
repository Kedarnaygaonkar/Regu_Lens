"""Pydantic models for document sections — aligned with Multi-Document Chunking at Scale spec."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SectionModel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    section_id: str
    id: Optional[str] = None
    document_id: str
    section_number: Optional[str] = None
    section_title: Optional[str] = None
    parent_section_id: Optional[str] = None
    parent_section: Optional[str] = None
    page_number: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None
    section_path: Optional[str] = None  # e.g., "1 > 1.2 > 1.2.3"
    text: str = ""
    tables: List[Dict[str, Any]] = Field(default_factory=list)
    footnotes: List[str] = Field(default_factory=list)
    references: List[str] = Field(default_factory=list)
    content_hash: str
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def sync_aliases(self) -> "SectionModel":
        if not self.id:
            self.id = self.section_id
        if self.page_number is None and self.page_start is not None:
            self.page_number = self.page_start
        if self.parent_section is None and self.section_path is not None:
            self.parent_section = self.section_path
        return self
