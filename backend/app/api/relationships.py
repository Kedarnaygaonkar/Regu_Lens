"""
Global Relationships API routes.
GET    /relationships
POST   /relationships
DELETE /relationships/{relationship_id}
GET    /relationships/resolve/{document_id}
POST   /relationships/auto-detect
"""
from __future__ import annotations

from typing import Optional

from datetime import date
from fastapi import APIRouter, HTTPException, Query

from app.detection.supersession_engine import (
    auto_detect_and_link_relationships,
    compare_documents,
    create_relationship,
    delete_relationship,
    get_all_relationships,
    resolve_operative_rule,
)
from app.models.relationship import DocumentRelationshipCreate

router = APIRouter(prefix="/relationships", tags=["Relationships"])


@router.get("", summary="List all document relationships (supersession graph)")
def list_relationships(
    relationship_type: Optional[str] = Query(None, description="Filter by AMENDS, SUPERSEDES, CONSOLIDATES, CLARIFIES, REFERENCES"),
):
    return get_all_relationships(relationship_type=relationship_type)


@router.post("", summary="Create a relationship link (AMENDS, SUPERSEDES, CONSOLIDATES, CLARIFIES, REFERENCES)")
def add_relationship(rel: DocumentRelationshipCreate):
    if not rel.source_document_id:
        raise HTTPException(status_code=400, detail="source_document_id is required")
    if rel.source_document_id == rel.target_document_id:
        raise HTTPException(status_code=400, detail="source_document_id and target_document_id must differ")
    try:
        created = create_relationship(
            source_document_id=rel.source_document_id,
            target_document_id=rel.target_document_id,
            relationship_type=rel.relationship_type,
            confidence=rel.confidence,
            evidence=rel.evidence,
            affected_sections=rel.affected_sections,
            effective_date=rel.effective_date,
            effective_from=rel.effective_from,
            metadata=rel.metadata,
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return created.model_dump()


@router.get("/compare", summary="Compare newer source document vs older target document side by side")
def compare_relationship_docs(
    source_id: str = Query(..., description="Newer source document_id"),
    target_id: str = Query(..., description="Older target document_id"),
):
    if source_id == target_id:
        raise HTTPException(400, "Choose two different documents")
    try:
        return compare_documents(source_id=source_id, target_id=target_id)
    except LookupError as exc:
        raise HTTPException(404, "Comparison document not found") from exc


@router.get("/resolve/{document_id}", summary="Resolve currently operative document along supersession chain")
def resolve_rule(document_id: str, as_of: Optional[date] = None):
    return resolve_operative_rule(document_id, as_of)


@router.post("/auto-detect", summary="Auto-detect cross-document references and supersession links")
def auto_detect():
    return auto_detect_and_link_relationships()


@router.delete("/{relationship_id}", summary="Delete a relationship link")
def remove_relationship(relationship_id: str):
    if not delete_relationship(relationship_id):
        raise HTTPException(status_code=404, detail=f"Relationship {relationship_id} not found")
    return {"deleted": True, "relationship_id": relationship_id}
