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


def document_catalog(ids=None, *, with_versions=False):
    """Fetch only public source fields for reuse across a single search request."""
    query = {} if ids is None else {"document_id": {"$in": list(ids)}}
    fields = ("document_id", "title", "doc_title", "issuer", "status", "publication_date",
              "effective_date", "document_type", "source_type", "binding_status", "version", "source_url")
    if with_versions:
        fields += ("base_status", "index_pending", "supersedes_document_id", "search_revision", "updated_at", "_id")
    projection = {"_id": 0, **dict.fromkeys(fields, 1)}
    return {d["document_id"]: d for d in get_sync_db()[Collections.DOCUMENTS].find(query, projection)}


def _enrich_with_document_info(results: List[Dict], catalog=None) -> List[Dict]:
    """Attach canonical document metadata to each chunk."""
    if not results:
        return []
    docs = catalog if catalog is not None else document_catalog({r.get("document_id") for r in results})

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
    *, snapshot=None, index_provider=None, catalog=None, answer_only=False,
) -> List[Dict[str, Any]]:
    """Apply the same set of eligible documents before ranking in either search."""
    from app.detection.supersession_engine import version_snapshot
    filters = dict(filters or {})
    day = filters.get("as_of")
    if filters.get("year") and not day:
        day = f"{int(filters['year']):04d}-12-31"
    statuses, eligible, _ = (snapshot or version_snapshot)(day)
    if filters.get("document_id"):
        eligible = eligible.intersection([filters["document_id"]])
    if not include_superseded:
        eligible = {i for i in eligible if statuses[i] not in ("SUPERSEDED", "HISTORICAL")}
    if not eligible:
        return []
    filters["_eligible"] = sorted(eligible)
    # Status stored on the chunk describes today, not the requested historical day.
    include_superseded = True
    vector_results: List[Dict[str, Any]] = []
    keyword_results: List[Dict[str, Any]] = []

    from app.retrieval.local_index import local_lookup, _copy_value
    local = local_lookup(filters, query, query_embedding if use_vector else [], top_k * 2, use_keyword, for_fusion=True, index_provider=index_provider)
    if local is not None:
        vector_results, keyword_results = local

    if local is None and use_vector and query_embedding:
        vector_results = vector_search(
            query_embedding=query_embedding,
            top_k=top_k * 2,
            filters=filters,
            include_superseded=include_superseded,
            chunking_strategy="structure_aware",
        )

    if local is None and use_keyword:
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
    # Fusion writes top-level scores only. Detach nested metadata once for
    # the finalists instead of copying all candidates in both ranked lists.
    finalists = deduped[:top_k]
    if local is not None and answer_only:
        # Fusion already owns the top-level dictionaries. The answer path uses
        # scalar metadata only and never exposes the index's provenance arrays.
        for row in finalists:
            row.pop("provenance_refs", None)
            meta = row.get("metadata") or {}
            row["metadata"] = {key: meta[key] for key in (
                "page_number", "section_heading", "source_type", "issuer", "source_url", "binding_status"
            ) if key in meta}
    elif local is not None:
        finalists = [_copy_value(row) for row in finalists]
    enriched = _enrich_with_document_info(finalists, catalog)
    for item in enriched:
        item["document_status"] = statuses[item["document_id"]]
        if day:
            item["as_of"] = str(day)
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

    from app.retrieval.vector_search import _build_filter
    filter_doc = _build_filter(filters, include_superseded)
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
