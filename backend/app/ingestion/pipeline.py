"""
ReguLens Document Ingestion Pipeline.

Implements the full pipeline:
    PDF / Poster Image → extract (with OCR fallback) → detect structure → chunk →
    store normalized RBI metadata (doc_title, source_type, binding_status, source_url,
    effective_date, page_number, section_heading) → embed → store in MongoDB
"""
from __future__ import annotations

import os
import shutil
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import get_settings
from app.database import Collections, get_sync_db
from app.ingestion.chunker import structure_aware_chunk
from app.ingestion.naive_chunker import naive_chunk_text
from app.ingestion.pdf_extractor import ExtractedDocument, extract_document
from app.ingestion.structure_detector import DetectedSection, detect_structure
from app.models.chunk import ChunkModel
from app.models.document import (
    DocumentCreate,
    DocumentModel,
    infer_source_and_binding,
)
from app.models.section import SectionModel
from app.utils.hashing import file_sha256, sha256_hash
from app.utils.logging import get_logger
from app.utils.text_utils import detect_circular_references

logger = get_logger(__name__)


class IngestionResult:
    def __init__(self):
        self.document_id: Optional[str] = None
        self.was_duplicate: bool = False
        self.sections_created: int = 0
        self.chunks_created: int = 0
        self.naive_chunks_created: int = 0
        self.extraction_method: str = "pymupdf"
        self.ocr_pages: List[int] = []
        self.source_type: str = "circular"
        self.binding_status: str = "binding"
        self.elapsed_seconds: float = 0.0
        self.errors: List[str] = []
        self.warnings: List[str] = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document_id": self.document_id,
            "was_duplicate": self.was_duplicate,
            "sections_created": self.sections_created,
            "chunks_created": self.chunks_created,
            "naive_chunks_created": self.naive_chunks_created,
            "extraction_method": self.extraction_method,
            "ocr_pages": self.ocr_pages,
            "source_type": self.source_type,
            "binding_status": self.binding_status,
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "errors": self.errors,
            "warnings": self.warnings,
        }


def _save_upload(file_path: str, upload_dir: str, content_hash: str) -> str:
    """Copy uploaded file to the upload directory using hash-prefixed filename."""
    os.makedirs(upload_dir, exist_ok=True)
    orig_name = Path(file_path).name
    dest = os.path.join(upload_dir, f"{content_hash[:10]}_{orig_name}")
    if os.path.abspath(file_path) != os.path.abspath(dest):
        shutil.copy2(file_path, dest)
    return dest


def _store_document(db, doc_model: DocumentModel):
    """Store document record if content_hash is new. Returns (document_id, was_duplicate)."""
    col = db[Collections.DOCUMENTS]
    doc_dict = doc_model.model_dump()
    existing = col.find_one({"content_hash": doc_model.content_hash})
    if existing:
        logger.info(f"Document already exists (content_hash match): {existing['document_id']}")
        return existing["document_id"], True

    doc_dict["base_status"] = doc_dict["status"]
    doc_dict["index_pending"] = True
    col.insert_one(doc_dict)
    return doc_model.document_id, False


def _store_sections(
    db,
    document_id: str,
    sections: List[DetectedSection],
) -> Dict[str, str]:
    """Key occurrences by order. Section numbers can restart in each annexure."""
    col = db[Collections.SECTIONS]
    section_id_map = {}
    parents = {}
    for idx, sec in enumerate(sections):
        uid = str(uuid.uuid4())
        section_id_map[str(idx) + ":occurrence"] = uid
        parents = {k: v for k, v in parents.items() if v[0] < sec.level}
        parent = parents.get(sec.parent_section_number)
        section = SectionModel(
            section_id=uid, document_id=document_id, section_number=sec.section_number,
            section_title=sec.section_title, parent_section_id=parent[1] if parent else None,
            section_path=sec.section_path, page_start=sec.page_start, page_end=sec.page_end,
            text=sec.text, tables=sec.tables, footnotes=sec.footnotes, references=sec.references,
            content_hash=sha256_hash(sec.text), metadata={
                "page_number": sec.page_start, "section_heading": f"§{sec.section_number} {sec.section_title}",
                "parent_heading_title": parent[2] if parent else None, "footnote_pages": sec.footnote_pages,
            },
        )
        sec.parent_heading_title = parent[2] if parent else None
        col.insert_one(section.model_dump())
        parents[sec.section_number] = (sec.level, uid, sec.section_title)
    return section_id_map


def _store_chunks(db, chunks: List[ChunkModel]) -> int:
    """The file hash protects retries. Preserve each location inside this file."""
    col = db[Collections.CHUNKS]
    stored = 0
    for chunk in chunks:
        doc = chunk.model_dump()
        # Promote normalized RBI retrieval metadata onto top-level & metadata for fast indexing
        meta = doc.get("metadata") or {}
        doc["source_type"] = meta.get("source_type")
        doc["binding_status"] = meta.get("binding_status")
        col.insert_one(doc)
        stored += 1
    return stored


def ingest_pdf(
    pdf_path: str,
    document_meta: DocumentCreate,
    use_structure_aware: bool = True,
    also_create_naive_chunks: bool = True,
    embedding_provider=None,
    enable_ocr: bool = True,
    document_id_override: Optional[str] = None,
) -> IngestionResult:
    """
    Main ingestion entry point (supports PDFs, scanned brochures, and poster images).
    """
    result = IngestionResult()
    start_time = time.time()
    settings = get_settings()
    db = get_sync_db()

    try:
        logger.info(f"Starting ingestion: {pdf_path}")
        content_hash = file_sha256(pdf_path)

        source_type, binding_status = infer_source_and_binding(
            document_meta.document_type,
            document_meta.source_type,
            document_meta.binding_status,
        )
        result.source_type = source_type
        result.binding_status = binding_status

        existing = db[Collections.DOCUMENTS].find_one({"content_hash": content_hash})
        if existing:
            logger.info(f"Exact duplicate detected: {existing['document_id']}")
            result.document_id = existing["document_id"]
            result.was_duplicate = True
            result.extraction_method = existing.get("metadata", {}).get("extraction_method", "pymupdf")
            result.source_type = existing.get("source_type", source_type)
            result.binding_status = existing.get("binding_status", binding_status)
            result.elapsed_seconds = time.time() - start_time
            return result

        stored_path = _save_upload(pdf_path, settings.upload_dir, content_hash)

        extracted: ExtractedDocument = extract_document(pdf_path, enable_ocr=enable_ocr)
        result.extraction_method = extracted.extraction_method
        result.ocr_pages = extracted.ocr_pages

        if extracted.is_empty:
            result.errors.append("Document extraction yielded empty text (try installing Tesseract OCR for image-only files)")
            result.elapsed_seconds = time.time() - start_time
            return result

        sections: List[DetectedSection] = detect_structure(extracted)
        detected_refs = detect_circular_references(extracted.full_text)

        document_id = document_id_override or str(uuid.uuid4())
        doc_title = document_meta.title or extracted.metadata.get("title") or extracted.filename
        summary = (
            (extracted.full_text[:500] + "…")
            if len(extracted.full_text) > 500
            else extracted.full_text
        )

        doc_model = DocumentModel(
            document_id=document_id,
            id=document_id,
            title=doc_title,
            doc_title=doc_title,
            source=document_meta.source or source_type,
            issuer=document_meta.issuer,
            document_type=document_meta.document_type,
            source_type=source_type,
            binding_status=binding_status,
            source_url=document_meta.source_url,
            original_filename=document_meta.original_filename or extracted.filename,
            publication_date=document_meta.publication_date,
            effective_date=document_meta.effective_date,
            version=document_meta.version,
            status=document_meta.status,
            supersedes_document_id=document_meta.supersedes_document_id,
            summary=summary,
            file_path=stored_path,
            content_hash=content_hash,
            metadata={
                **document_meta.metadata,
                "doc_title": doc_title,
                "source_type": source_type,
                "binding_status": binding_status,
                "source_url": document_meta.source_url,
                "effective_date": (
                    document_meta.effective_date.isoformat()
                    if isinstance(document_meta.effective_date, datetime)
                    else document_meta.effective_date
                ),
                "pdf_metadata": extracted.metadata,
                "total_pages": extracted.total_pages,
                "extraction_method": extracted.extraction_method,
                "ocr_pages": extracted.ocr_pages,
                "detected_references": detected_refs[:30],
            },
        )

        doc_id, was_dup = _store_document(db, doc_model)
        if was_dup:
            result.document_id = doc_id
            result.was_duplicate = True
            result.elapsed_seconds = time.time() - start_time
            return result

        result.document_id = document_id

        section_id_map = _store_sections(db, document_id, sections)
        result.sections_created = len(section_id_map)

        eff_iso = (
            document_meta.effective_date.isoformat()
            if isinstance(document_meta.effective_date, datetime)
            else None
        )

        common_chunk_meta = {
            "doc_title": doc_title,
            "issuer": document_meta.issuer,
            "document_type": document_meta.document_type.value,
            "source_type": source_type,
            "binding_status": binding_status,
            "source_url": document_meta.source_url,
            "effective_date": eff_iso,
        }

        if use_structure_aware:
            struct_chunks = structure_aware_chunk(
                sections=sections,
                document_id=document_id,
                section_ids=section_id_map,
                max_chunk_chars=settings.structure_aware_max_chunk_size * 4,
                document_status=document_meta.status.value,
                effective_date=document_meta.effective_date,
            )
            for c in struct_chunks:
                heading = f"§{c.section_number} {c.section_title}".strip() if c.section_number else (c.section_title or "")
                c.metadata.update({
                    **common_chunk_meta,
                    "chunking_strategy": "structure_aware",
                    "page_number": c.page_number or c.page_start,
                    "section_heading": heading,
                })
            result.chunks_created = _store_chunks(db, struct_chunks)

        if also_create_naive_chunks:
            naive_chunks = naive_chunk_text(
                text=extracted.full_text,
                document_id=document_id,
                chunk_size=settings.naive_chunk_size,
                overlap=settings.naive_chunk_overlap,
                document_status=document_meta.status.value,
            )
            for c in naive_chunks:
                c.metadata.update({
                    **common_chunk_meta,
                    "chunking_strategy": "naive",
                    "page_number": c.page_start,
                    "section_heading": "",
                })
                c.content_hash = sha256_hash(c.text + ":naive")
            result.naive_chunks_created = _store_chunks(db, naive_chunks)

        if embedding_provider is not None:
            _embed_chunks(db, document_id, embedding_provider, strategy="structure_aware")
            if also_create_naive_chunks:
                _embed_chunks(db, document_id, embedding_provider, strategy="naive")

        db[Collections.DOCUMENTS].update_one(
            {"document_id": document_id},
            {"$set": {"search_revision": str(uuid.uuid4())}, "$unset": {"index_pending": ""}},
        )
        result.elapsed_seconds = time.time() - start_time
        logger.info(
            f"Ingestion complete: doc_id={document_id}, source_type={source_type}, "
            f"binding={binding_status}, method={result.extraction_method}, "
            f"sections={result.sections_created}, chunks={result.chunks_created}, "
            f"elapsed={result.elapsed_seconds:.2f}s"
        )
        return result

    except Exception as exc:
        # Undo only records inserted by this attempt so a retry is not a false duplicate.
        if result.document_id and not result.was_duplicate:
            for name in (Collections.CHUNKS, Collections.SECTIONS, Collections.DOCUMENTS):
                db[name].delete_many({"document_id": result.document_id})
        logger.error(f"Ingestion failed: {exc}", exc_info=True)
        result.errors.append(str(exc))
        result.elapsed_seconds = time.time() - start_time
        return result


def _embed_chunks(
    db,
    document_id: str,
    embedding_provider,
    strategy: str = "structure_aware",
) -> None:
    """Generate and store embeddings for un-embedded chunks of a document."""
    col = db[Collections.CHUNKS]
    chunks = list(
        col.find(
            {
                "document_id": document_id,
                "embedding": None,
                "metadata.chunking_strategy": strategy,
            }
        )
    )
    if not chunks:
        return

    texts = [c["text"] for c in chunks]
    logger.info(f"Embedding {len(texts)} ({strategy}) chunks for document {document_id}")

    embeddings = embedding_provider.embed_texts(texts)
    if len(chunks) != len(embeddings) or any(not e for e in embeddings):
        raise ValueError("Embedding provider returned incomplete results")
    for chunk_doc, embedding in zip(chunks, embeddings):
        col.update_one(
            {"chunk_id": chunk_doc["chunk_id"]},
            {
                "$set": {
                    "embedding": embedding,
                    "embedding_model": embedding_provider.model_name,
                    "embedding_version": "1.0",
                }
            },
        )
    logger.info(f"Stored {len(embeddings)} embeddings for document {document_id} ({strategy})")
