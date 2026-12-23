"""
Vector Search retrieval for ReguLens.
Uses MongoDB Atlas $vectorSearch when available, and seamlessly falls back to
exact local cosine similarity over stored chunk embeddings on local MongoDB / mongomock.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np

from app.database import Collections, get_sync_db, is_mock_db

logger = logging.getLogger(__name__)

VECTOR_INDEX_NAME = "chunks_vector_index"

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


def vector_search(
    query_embedding: List[float],
    top_k: int = 10,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
    chunking_strategy: Optional[str] = "structure_aware",
) -> List[Dict[str, Any]]:
    """
    Perform vector similarity search across chunks.
    Tries MongoDB Atlas $vectorSearch first, then falls back to local cosine similarity.
    """
    if not query_embedding:
        return []

    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]

    # Atlas $vectorSearch only exists on MongoDB Atlas clusters
    if not is_mock_db() and not (filters or {}).get("section_number"):
        filter_doc = _build_filter(filters, include_superseded, chunking_strategy)
        pipeline = [
            {
                "$vectorSearch": {
                    "index": VECTOR_INDEX_NAME,
                    "path": "embedding",
                    "queryVector": query_embedding,
                    "numCandidates": min(top_k * 10, 1000),
                    "limit": top_k * 2,
                    **({"filter": filter_doc} if filter_doc else {}),
                }
            },
            {"$addFields": {"vector_score": {"$meta": "vectorSearchScore"}}},
            {"$project": {**_CHUNK_PROJECTION, "vector_score": 1}},
        ]
        try:
            results = list(chunks_col.aggregate(pipeline))
            if results:
                if chunking_strategy:
                    results = [
                        r for r in results
                        if r.get("metadata", {}).get("chunking_strategy", "structure_aware") == chunking_strategy
                    ]
                return results[:top_k]
        except Exception as e:
            logger.debug(f"Atlas $vectorSearch unavailable ({e}); using local cosine similarity fallback")

    return _local_cosine_search(
        query_embedding=query_embedding,
        top_k=top_k,
        filters=filters,
        include_superseded=include_superseded,
        chunking_strategy=chunking_strategy,
    )


def _local_cosine_search(
    query_embedding: List[float],
    top_k: int = 10,
    filters: Optional[Dict[str, Any]] = None,
    include_superseded: bool = False,
    chunking_strategy: Optional[str] = "structure_aware",
) -> List[Dict[str, Any]]:
    """Compute exact cosine similarity against stored chunk embeddings."""
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]

    mongo_filter = _build_filter(filters, include_superseded, chunking_strategy) or {}
    mongo_filter["embedding"] = {"$ne": None}

    q_vec = np.asarray(query_embedding, dtype=np.float32)
    q_norm = float(np.linalg.norm(q_vec))
    if q_norm == 0.0:
        return []
    q_vec = q_vec / q_norm

    scored: List[tuple[float, Dict[str, Any]]] = []
    projection = {**_CHUNK_PROJECTION, "embedding": 1}
    for doc in chunks_col.find(mongo_filter, projection):
        emb = doc.pop("embedding", None)
        if not emb or len(emb) != len(q_vec):
            continue
        c_vec = np.asarray(emb, dtype=np.float32)
        c_norm = float(np.linalg.norm(c_vec))
        if c_norm == 0.0:
            continue
        score = float(np.dot(q_vec, c_vec) / c_norm)
        doc["vector_score"] = score
        scored.append((score, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [doc for _, doc in scored[:top_k]]


def _build_filter(filters, include_superseded, chunking_strategy="structure_aware"):
    """One Mongo predicate for vector search, full text, BM25 and regex."""
    import re
    from datetime import datetime, time
    from app.detection.supersession_engine import utc_day

    f = filters or {}
    match = {}
    if chunking_strategy:
        match["metadata.chunking_strategy"] = chunking_strategy
    if not include_superseded:
        match["document_status"] = {"$nin": ["SUPERSEDED", "HISTORICAL"]}
    if "_eligible" in f:
        match["document_id"] = {"$in": f["_eligible"]}
    elif f.get("document_id"):
        match["document_id"] = str(f["document_id"])
    for name in ("issuer", "document_type", "source_type", "binding_status"):
        if f.get(name):
            value = str(f[name])
            match["metadata." + name] = value.lower() if name in ("source_type", "binding_status") else value
    if f.get("section_number"):
        match["section_number"] = {"$regex": "^" + re.escape(str(f["section_number"])) + r"(?:\.|$)"}
    if f.get("from_date"):
        match.setdefault("effective_date", {})["$gte"] = datetime.combine(utc_day(f["from_date"]), time.min)
    if f.get("to_date"):
        match.setdefault("effective_date", {})["$lte"] = datetime.combine(utc_day(f["to_date"]), time.max)
    return match
