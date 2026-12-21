"""
Keyword retrieval for ReguLens.
Uses MongoDB Atlas Search ($search) when available, and seamlessly falls back to
an IDF-weighted BM25-style token + phrase scorer on local MongoDB / mongomock.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from typing import Any, Dict, List, Optional

from app.database import Collections, get_sync_db, is_mock_db

logger = logging.getLogger(__name__)

TEXT_INDEX_NAME = "chunks_text_index"

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "are", "was", "were",
    "has", "have", "had", "not", "but", "can", "will", "what", "which", "who",
    "how", "when", "where", "why", "does", "did", "all", "any", "into", "about",
    "under", "per", "its", "their", "shall", "may", "been", "being", "also",
    "between", "than", "then", "such", "more", "most", "other", "over", "only",
    "is", "in", "of", "on", "at", "to", "by", "as", "an", "be", "or", "it", "if",
    "do", "so", "up", "no", "we", "our", "you", "your", "they", "them", "must",
}

_TOKEN_RE = re.compile(r"[a-z0-9₹%./-]+")

_CHUNK_PROJECTION = {
    "_id": 0,
    "chunk_id": 1,
    "document_id": 1,
    "section_id": 1,
    "section_number": 1,
    "section_title": 1,
    "parent_section": 1,
    "text": 1,
    "page_number": 1,
    "page_start": 1,
    "page_end": 1,
    "document_status": 1,
    "effective_date": 1,
    "chunk_type": 1,
    "content_hash": 1,
    "canonical_chunk_id": 1,
    "provenance_refs": 1,
    "source_type": 1,
    "binding_status": 1,
    "metadata": 1,
}


def tokenize_query(text: str) -> List[str]:
    tokens = [t.strip(".,;:()[]{}") for t in _TOKEN_RE.findall((text or "").lower())]
    filtered = [t for t in tokens if (len(t) >= 2 or t.isdigit()) and t not in _STOPWORDS]
    return filtered or [t for t in tokens if len(t) >= 2]


def keyword_search(
    query: str,
    top_k: int = 10,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
    chunking_strategy: Optional[str] = "structure_aware",
) -> List[Dict[str, Any]]:
    """
    Perform keyword search across chunks.
    Tries MongoDB Atlas $search first, falling back to local BM25-style ranking.
    """
    if not (query or "").strip():
        return []

    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]

    if not is_mock_db():
        must_clauses: List[Dict[str, Any]] = [
            {"text": {"query": query, "path": "text", "fuzzy": {"maxEdits": 1}}}
        ]
        if not include_superseded:
            must_clauses.append({
                "in": {
                    "path": "document_status",
                    "value": ["CURRENT", "AMENDED", "PARTIALLY_SUPERSEDED", "UNKNOWN"],
                }
            })
        pipeline = [
            {"$search": {"index": TEXT_INDEX_NAME, "compound": {"must": must_clauses}}},
            {"$addFields": {"keyword_score": {"$meta": "searchScore"}}},
            {"$limit": top_k * 2},
            {"$project": {**_CHUNK_PROJECTION, "keyword_score": 1}},
        ]
        try:
            results = list(chunks_col.aggregate(pipeline))
            if results:
                results = _apply_post_filters(results, filters, chunking_strategy)
                if results:
                    return results[:top_k]
        except Exception as e:
            logger.debug(f"Atlas $search unavailable ({e}); using local BM25 fallback")

    return _local_bm25_search(
        query=query,
        top_k=top_k,
        filters=filters,
        include_superseded=include_superseded,
        chunking_strategy=chunking_strategy,
    )


def _apply_post_filters(
    results: List[Dict[str, Any]],
    filters: Optional[Dict[str, Any]],
    chunking_strategy: Optional[str],
) -> List[Dict[str, Any]]:
    out = []
    for r in results:
        meta = r.get("metadata") or {}
        if chunking_strategy and meta.get("chunking_strategy", "structure_aware") != chunking_strategy:
            continue
        if filters:
            if filters.get("document_id") and r.get("document_id") != filters["document_id"]:
                continue
            if filters.get("source_type") and (meta.get("source_type") or r.get("source_type")) != str(filters["source_type"]).lower():
                continue
            if filters.get("binding_status") and (meta.get("binding_status") or r.get("binding_status")) != str(filters["binding_status"]).lower():
                continue
            if filters.get("issuer") and meta.get("issuer") != filters["issuer"]:
                continue
            if filters.get("document_type") and meta.get("document_type") != filters["document_type"]:
                continue
        out.append(r)
    return out


def _local_bm25_search(
    query: str,
    top_k: int = 10,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
    chunking_strategy: Optional[str] = "structure_aware",
) -> List[Dict[str, Any]]:
    """Lightweight BM25 + heading/phrase boost keyword search on MongoDB chunks."""
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]

    query_tokens = tokenize_query(query)
    if not query_tokens:
        return []
    query_token_set = set(query_tokens)
    query_lower = query.lower().strip()

    filter_doc: Dict[str, Any] = {}
    if chunking_strategy:
        filter_doc["metadata.chunking_strategy"] = chunking_strategy
    if not include_superseded:
        filter_doc["document_status"] = {"$nin": ["SUPERSEDED", "HISTORICAL"]}
    if filters:
        if filters.get("document_id"):
            filter_doc["document_id"] = filters["document_id"]
        if filters.get("source_type"):
            filter_doc["metadata.source_type"] = str(filters["source_type"]).lower()
        if filters.get("binding_status"):
            filter_doc["metadata.binding_status"] = str(filters["binding_status"]).lower()
        if filters.get("issuer"):
            filter_doc["metadata.issuer"] = filters["issuer"]
        if filters.get("document_type"):
            filter_doc["metadata.document_type"] = filters["document_type"]

    docs = list(chunks_col.find(filter_doc, _CHUNK_PROJECTION))
    if not docs:
        return []

    # Compute document frequencies
    N = len(docs)
    tokenized_docs: List[List[str]] = []
    df: Counter = Counter()
    total_len = 0

    for doc in docs:
        combined = f"{doc.get('section_title') or ''} {doc.get('text') or ''}"
        toks = tokenize_query(combined)
        tokenized_docs.append(toks)
        total_len += len(toks)
        for t in set(toks) & query_token_set:
            df[t] += 1

    avgdl = max(total_len / max(N, 1), 1.0)
    k1, b = 1.5, 0.75

    scored: List[tuple[float, Dict[str, Any]]] = []
    for doc, toks in zip(docs, tokenized_docs):
        if not toks:
            continue
        tf_counts = Counter(toks)
        dl = len(toks)
        score = 0.0
        matched = 0
        for qt in query_token_set:
            tf = tf_counts.get(qt, 0)
            if tf == 0:
                continue
            matched += 1
            idf = math.log(1.0 + (N - df[qt] + 0.5) / (df[qt] + 0.5))
            denom = tf + k1 * (1.0 - b + b * dl / avgdl)
            score += idf * (tf * (k1 + 1.0)) / denom

        if score <= 0.0:
            continue

        # Normalize lightly by query coverage and boost exact phrase/heading hits
        coverage = matched / len(query_token_set)
        text_lower = (doc.get("text") or "").lower()
        title_lower = (doc.get("section_title") or "").lower()
        phrase_boost = 1.35 if len(query_lower) > 5 and query_lower in text_lower else 1.0
        heading_boost = 1.2 if any(qt in title_lower for qt in query_token_set) else 1.0
        final_score = score * (0.5 + 0.5 * coverage) * phrase_boost * heading_boost

        doc["keyword_score"] = float(final_score)
        doc["token_coverage"] = float(coverage)
        scored.append((final_score, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for _, doc in scored[:top_k]]


def document_text_search(query: str, top_k: int = 10) -> List[Dict[str, Any]]:
    """Search in the documents collection by title/metadata."""
    db = get_sync_db()
    docs_col = db[Collections.DOCUMENTS]

    if not is_mock_db():
        pipeline = [
            {
                "$search": {
                    "index": "documents_text_index",
                    "text": {
                        "query": query,
                        "path": ["title", "summary", "issuer"],
                        "fuzzy": {"maxEdits": 1},
                    },
                }
            },
            {"$addFields": {"search_score": {"$meta": "searchScore"}}},
            {"$limit": top_k},
            {"$project": {"_id": 0, "document_id": 1, "title": 1, "issuer": 1, "status": 1, "search_score": 1}},
        ]
        try:
            return list(docs_col.aggregate(pipeline))
        except Exception:
            pass

    escaped = re.escape(query.strip())
    return list(
        docs_col.find(
            {"$or": [
                {"title": {"$regex": escaped, "$options": "i"}},
                {"summary": {"$regex": escaped, "$options": "i"}},
            ]},
            {"_id": 0, "document_id": 1, "title": 1, "issuer": 1, "status": 1},
        ).limit(top_k)
    )
