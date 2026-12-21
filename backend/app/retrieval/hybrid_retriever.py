"""
Hybrid Retriever for ReguLens.

Pipeline:
  1. Vector search (Atlas $vectorSearch or local cosine similarity fallback)
  2. Keyword search (Atlas $search or local BM25 fallback)
  3. Candidate fusion (Reciprocal Rank Fusion)
  4. Duplicate reduction (collapse exact-hash matches, preserving provenance)
  5. Enrich with document metadata (doc_title, source_type, binding_status, source_url, effective_date)
  6. Return final evidence set
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

from app.database import Collections, get_sync_db
from app.retrieval.keyword_search import keyword_search
from app.retrieval.vector_search import vector_search

logger = logging.getLogger(__name__)


def _reciprocal_rank_fusion(
    vector_results: List[Dict],
    keyword_results: List[Dict],
    k: int = 60,
) -> List[Dict]:
    """Combine vector and keyword results using Reciprocal Rank Fusion (RRF)."""
    scores: Dict[str, float] = {}
    chunk_map: Dict[str, Dict] = {}

    for rank, result in enumerate(vector_results, start=1):
        chunk_id = result["chunk_id"]
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
        if chunk_id not in chunk_map:
            chunk_map[chunk_id] = {**result, "score_type": "vector"}
        else:
            chunk_map[chunk_id]["vector_score"] = result.get("vector_score", 0.0)

    for rank, result in enumerate(keyword_results, start=1):
        chunk_id = result["chunk_id"]
        scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
        if chunk_id not in chunk_map:
            chunk_map[chunk_id] = {**result, "score_type": "keyword"}
        else:
            chunk_map[chunk_id]["keyword_score"] = result.get("keyword_score", 0.0)
            chunk_map[chunk_id]["token_coverage"] = result.get("token_coverage", 0.0)
            chunk_map[chunk_id]["score_type"] = "hybrid"

    sorted_ids = sorted(scores.keys(), key=lambda cid: scores[cid], reverse=True)
    results = []
    for cid in sorted_ids:
        chunk = chunk_map[cid]
        chunk["hybrid_score"] = scores[cid]
        results.append(chunk)
    return results


def _deduplicate_results(results: List[Dict]) -> List[Dict]:
    """Collapse exact content_hash duplicates while preserving provenance doc IDs."""
    seen_hashes: Dict[str, Dict] = {}

    for result in results:
        h = result.get("content_hash", result["chunk_id"])
        if h not in seen_hashes:
            seen_hashes[h] = result
            seen_hashes[h]["provenance_doc_ids"] = [result.get("document_id", "")]
        else:
            existing = seen_hashes[h]
            doc_id = result.get("document_id", "")
            if doc_id and doc_id not in existing.get("provenance_doc_ids", []):
                existing.setdefault("provenance_doc_ids", []).append(doc_id)

    return list(seen_hashes.values())


def _enrich_with_document_info(results: List[Dict]) -> List[Dict]:
    """Attach canonical RBI document metadata to each chunk."""
    if not results:
        return []
    db = get_sync_db()
    docs_col = db[Collections.DOCUMENTS]

    doc_ids = list({r.get("document_id") for r in results if r.get("document_id")})
    docs = {
        d["document_id"]: d
        for d in docs_col.find(
            {"document_id": {"$in": doc_ids}},
            {
                "_id": 0,
                "document_id": 1,
                "title": 1,
                "doc_title": 1,
                "issuer": 1,
                "status": 1,
                "publication_date": 1,
                "effective_date": 1,
                "document_type": 1,
                "source_type": 1,
                "binding_status": 1,
                "version": 1,
                "source_url": 1,
            },
        )
    }

    for result in results:
        doc_id = result.get("document_id")
        meta = result.get("metadata") or {}
        if doc_id and doc_id in docs:
            doc = docs[doc_id]
            title = doc.get("doc_title") or doc.get("title", "")
            result["document_title"] = title
            result["doc_title"] = title
            result["document_issuer"] = doc.get("issuer", "")
            result["publication_date"] = doc.get("publication_date")
            result["document_effective_date"] = doc.get("effective_date")
            result["document_version"] = doc.get("version")
            result["document_type"] = doc.get("document_type", "")
            result["source_type"] = doc.get("source_type") or meta.get("source_type")
            result["binding_status"] = doc.get("binding_status") or meta.get("binding_status")
            result["source_url"] = doc.get("source_url") or meta.get("source_url")
            result["document_status"] = doc.get("status", result.get("document_status", "UNKNOWN"))
        result["page_number"] = result.get("page_start") or meta.get("page_number")
        result["section_heading"] = meta.get("section_heading") or (
            f"§{result.get('section_number', '')} {result.get('section_title', '')}".strip()
        )
    return results


def hybrid_retrieve(
    query: str,
    query_embedding: List[float],
    top_k: int = 10,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
    use_vector: bool = True,
    use_keyword: bool = True,
) -> List[Dict[str, Any]]:
    """Main hybrid retrieval function."""
    vector_results: List[Dict[str, Any]] = []
    keyword_results: List[Dict[str, Any]] = []

    if use_vector and query_embedding:
        vector_results = vector_search(
            query_embedding=query_embedding,
            top_k=top_k * 2,
            filters=filters,
            include_superseded=include_superseded,
            chunking_strategy="structure_aware",
        )

    if use_keyword:
        keyword_results = keyword_search(
            query=query,
            top_k=top_k * 2,
            filters=filters,
            include_superseded=include_superseded,
            chunking_strategy="structure_aware",
        )

    if not vector_results and not keyword_results:
        keyword_results = _fallback_text_search(query, top_k * 2, filters, include_superseded)

    if vector_results or keyword_results:
        fused = _reciprocal_rank_fusion(vector_results, keyword_results)
    else:
        fused = []

    deduped = _deduplicate_results(fused)
    enriched = _enrich_with_document_info(deduped)
    final = enriched[:top_k]

    logger.info(
        f"Hybrid retrieval: {len(vector_results)} vector + {len(keyword_results)} keyword → "
        f"{len(final)} final results"
    )
    return final


def _fallback_text_search(
    query: str,
    top_k: int,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
) -> List[Dict[str, Any]]:
    """Safe regex fallback constrained to structure_aware chunks and active filters."""
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]

    filter_doc: Dict[str, Any] = {"metadata.chunking_strategy": "structure_aware"}
    if not include_superseded:
        filter_doc["document_status"] = {"$nin": ["SUPERSEDED", "HISTORICAL"]}
    if filters:
        if filters.get("document_id"):
            filter_doc["document_id"] = filters["document_id"]
        if filters.get("source_type"):
            filter_doc["metadata.source_type"] = str(filters["source_type"]).lower()
        if filters.get("binding_status"):
            filter_doc["metadata.binding_status"] = str(filters["binding_status"]).lower()

    words = [re.escape(w) for w in (query or "").split()[:6] if len(w) >= 2]
    if not words:
        return []
    filter_doc["text"] = {"$regex": "|".join(words), "$options": "i"}

    projection = {
        "_id": 0,
        "chunk_id": 1, "document_id": 1, "section_id": 1,
        "section_number": 1, "section_title": 1, "parent_section": 1,
        "text": 1, "page_start": 1, "page_end": 1,
        "document_status": 1, "effective_date": 1,
        "chunk_type": 1, "content_hash": 1, "source_type": 1, "binding_status": 1,
        "metadata": 1,
    }

    results = list(chunks_col.find(filter_doc, projection).limit(top_k))
    for r in results:
        r["keyword_score"] = 0.5
    return results
