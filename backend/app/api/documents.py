"""
Documents API routes.
POST /documents/upload   (supports PDFs and poster images with OCR fallback)
GET  /documents          (includes section_count, chunk_count, source_type, binding_status)
GET  /documents/{id}
GET  /documents/{id}/sections
GET  /documents/{id}/relationships
POST /documents/{id}/relationships
"""
from __future__ import annotations

import os
import re
from urllib.parse import urlsplit
import shutil
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile

from app.database import Collections, get_sync_db
from app.detection.supersession_engine import create_relationship, get_document_lineage
from app.embeddings import get_configured_embedding_provider
from app.ingestion.pdf_extractor import IMAGE_EXTENSIONS, PDF_EXTENSIONS
from app.ingestion.pipeline import ingest_pdf
from app.models.document import (
    DocumentCreate,
    DocumentStatus,
    DocumentType,
    infer_source_and_binding,
)
from app.models.relationship import DocumentRelationshipCreate

from app.detection.supersession_engine import version_snapshot

router = APIRouter(prefix="/documents", tags=["Documents"])

ALLOWED_EXTENSIONS = PDF_EXTENSIONS | IMAGE_EXTENSIONS | {".txt", ".md"}


@router.post("/upload", summary="Upload and ingest a regulatory PDF, brochure, or poster image")
async def upload_document(
    file: UploadFile = File(...),
    title: str = Form(...),
    issuer: str = Form("Reserve Bank of India"),
    document_type: DocumentType = Form(DocumentType.CIRCULAR),
    source_type: Optional[str] = Form(None),
    binding_status: Optional[str] = Form(None),
    status: DocumentStatus = Form(DocumentStatus.CURRENT),
    source_url: Optional[str] = Form(None),
    publication_date: Optional[str] = Form(None),
    effective_date: Optional[str] = Form(None),
    version: Optional[str] = Form(None),
    enable_ocr: bool = Form(True),
):
    """Upload a PDF or poster image and run the full ingestion pipeline (with OCR fallback)."""
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file type '{ext}'. Allowed: {sorted(ALLOWED_EXTENSIONS)}",
        )

    if source_url:
        try:
            url = urlsplit(source_url)
            valid = url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password
        except ValueError:
            valid = False
        if not valid:
            raise HTTPException(422, "Expected an HTTP or HTTPS source URL")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(delete=False, suffix=ext) as tmp:
            tmp_path = tmp.name
            shutil.copyfileobj(file.file, tmp)

        pub_dt = None
        eff_dt = None
        if publication_date:
            try:
                pub_dt = datetime.fromisoformat(publication_date)
            except ValueError as exc:
                raise HTTPException(422, "Invalid ISO date") from exc
        if effective_date:
            try:
                eff_dt = datetime.fromisoformat(effective_date)
            except ValueError as exc:
                raise HTTPException(422, "Invalid ISO date") from exc

        resolved_source, resolved_binding = infer_source_and_binding(
            document_type, source_type, binding_status
        )

        doc_meta = DocumentCreate(
            title=title,
            issuer=issuer,
            document_type=document_type,
            source_type=resolved_source,
            binding_status=resolved_binding,
            source_url=source_url,
            original_filename=file.filename or f"upload{ext}",
            publication_date=pub_dt,
            effective_date=eff_dt,
            version=version,
            status=status,
        )

        emb_provider = get_configured_embedding_provider()
        result = ingest_pdf(
            pdf_path=tmp_path,
            document_meta=doc_meta,
            embedding_provider=emb_provider,
            enable_ocr=enable_ocr,
        )

        if result.errors:
            raise HTTPException(status_code=500, detail="Document ingestion failed. Check the file and server logs.")

        return result.to_dict()
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


@router.get("", summary="List all documents")
def list_documents(
    status: Optional[str] = Query(None),
    issuer: Optional[str] = Query(None),
    document_type: Optional[str] = Query(None),
    source_type: Optional[str] = Query(None),
    binding_status: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    """List documents with optional filtering and section/chunk counts."""
    version_snapshot()
    db = get_sync_db()
    filter_doc: Dict[str, Any] = {}
    if status:
        filter_doc["status"] = status.upper()
    if issuer:
        filter_doc["issuer"] = {"$regex": re.escape(issuer), "$options": "i"}
    if document_type:
        filter_doc["document_type"] = document_type.upper()
    if source_type:
        filter_doc["source_type"] = source_type.lower()
    if binding_status:
        filter_doc["binding_status"] = binding_status.lower()

    docs = list(
        db[Collections.DOCUMENTS]
        .find(filter_doc, {"_id": 0, "file_path": 0})
        .sort("created_at", -1)
        .skip(skip)
        .limit(limit)
    )
    for d in docs:
        did = d["document_id"]
        d["section_count"] = db[Collections.SECTIONS].count_documents({"document_id": did})
        d["chunk_count"] = db[Collections.CHUNKS].count_documents(
            {"document_id": did, "metadata.chunking_strategy": "structure_aware"}
        )
    total = db[Collections.DOCUMENTS].count_documents(filter_doc)
    return {"documents": docs, "total": total, "skip": skip, "limit": limit}


@router.get("/{document_id}", summary="Get document details")
def get_document(document_id: str):
    db = get_sync_db()
    version_snapshot()
    doc = db[Collections.DOCUMENTS].find_one({"document_id": document_id}, {"_id": 0, "file_path": 0})
    if not doc:
        raise HTTPException(status_code=404, detail=f"Document {document_id} not found")

    doc["section_count"] = db[Collections.SECTIONS].count_documents({"document_id": document_id})
    doc["chunk_count"] = db[Collections.CHUNKS].count_documents(
        {"document_id": document_id, "metadata.chunking_strategy": "structure_aware"}
    )
    return doc


@router.get("/{document_id}/sections", summary="Get sections of a document")
def get_document_sections(document_id: str):
    db = get_sync_db()
    sections = list(
        db[Collections.SECTIONS]
        .find({"document_id": document_id}, {"_id": 0, "embedding": 0})
        .sort("page_start", 1)
    )
    return {"document_id": document_id, "sections": sections, "total": len(sections)}


@router.get("/{document_id}/relationships", summary="Get document relationships")
def get_document_relationships(document_id: str):
    return get_document_lineage(document_id)


@router.post("/{document_id}/relationships", summary="Add a document relationship")
def add_document_relationship(document_id: str, rel: DocumentRelationshipCreate):
    """Define a relationship where path `document_id` acts as source unless overridden."""
    source_id = document_id or rel.source_document_id
    if not source_id:
        raise HTTPException(status_code=400, detail="source_document_id is required")
    try:
        created = create_relationship(
            source_document_id=source_id,
            target_document_id=rel.target_document_id,
            relationship_type=rel.relationship_type,
            confidence=rel.confidence,
            evidence=rel.evidence,
            affected_sections=rel.affected_sections,
            effective_date=rel.effective_date,
            effective_from=rel.effective_from,
            metadata=rel.metadata,
        )
        return created.model_dump()
    except Exception as e:
        raise HTTPException(status_code=422, detail=str(e))
