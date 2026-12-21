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
    if not is_mock_db():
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


def _build_filter(
    filters: Optional[Dict[str, Any]],
    include_superseded: bool,
    chunking_strategy: Optional[str] = "structure_aware",
) -> Optional[Dict[str, Any]]:
    """Build MongoDB filter for vector search."""
    conditions: List[Dict[str, Any]] = []

    if chunking_strategy:
        conditions.append({"metadata.chunking_strategy": chunking_strategy})

    if not include_superseded:
        conditions.append({
            "document_status": {"$nin": ["SUPERSEDED", "HISTORICAL"]}
        })

    if filters:
        if filters.get("document_id"):
            conditions.append({"document_id": filters["document_id"]})
        if filters.get("issuer"):
            conditions.append({"metadata.issuer": filters["issuer"]})
        if filters.get("document_type"):
            conditions.append({"metadata.document_type": filters["document_type"]})
        if filters.get("source_type"):
            conditions.append({"metadata.source_type": str(filters["source_type"]).lower()})
        if filters.get("binding_status"):
            conditions.append({"metadata.binding_status": str(filters["binding_status"]).lower()})
        if "from_date" in filters or "to_date" in filters:
            date_filter: Dict[str, Any] = {}
            if "from_date" in filters:
                date_filter["$gte"] = filters["from_date"]
            if "to_date" in filters:
                date_filter["$lte"] = filters["to_date"]
            conditions.append({"effective_date": date_filter})
        if filters.get("section_number"):
            conditions.append({"section_number": {"$regex": f"^{filters['section_number']}"}})

    if not conditions:
        return None
    if len(conditions) == 1:
        return conditions[0]
    return {"$and": conditions}
