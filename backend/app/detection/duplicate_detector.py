"""
Near-Duplicate & Exact-Duplicate Detector for ReguLens.

Combines:
  1. Exact duplicates — SHA-256 content_hash
  2. Near-duplicates — 64-bit SimHash banding + RapidFuzz / TF-IDF cosine confirmation
  3. Semantic similarity — cosine similarity on stored embeddings

Guarantee: Duplicates are NEVER deleted.
Every duplicate group assigns a `canonical_chunk_id` and records `provenance_refs`
pointing back to every source document, version, section, and page — both in the
`duplicate_groups` collection AND directly on the chunk records.
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from rapidfuzz import fuzz

from app.database import Collections, get_sync_db
from app.utils.hashing import normalize_text

logger = logging.getLogger(__name__)

EXACT_THRESHOLD = 1.0
NEAR_DUP_THRESHOLD = 0.88
SEMANTIC_THRESHOLD = 0.92
SIMHASH_MAX_HAMMING = 8  # out of 64 bits

_WORD_RE = re.compile(r"[a-z0-9]{2,}")


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    a_arr = np.asarray(a, dtype=np.float32)
    b_arr = np.asarray(b, dtype=np.float32)
    norm_a = float(np.linalg.norm(a_arr))
    norm_b = float(np.linalg.norm(b_arr))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return float(np.dot(a_arr, b_arr) / (norm_a * norm_b))


def _text_similarity(a: str, b: str) -> float:
    return fuzz.token_set_ratio(normalize_text(a), normalize_text(b)) / 100.0


def compute_simhash(text: str) -> int:
    """Compute a 64-bit SimHash fingerprint over word shingles (NumPy-accelerated)."""
    tokens = _WORD_RE.findall(normalize_text(text))
    if not tokens:
        return 0
    features = tokens if len(tokens) < 2 else (tokens + [f"{tokens[i]}_{tokens[i+1]}" for i in range(len(tokens) - 1)])

    # Fast hash accumulation using 8-byte digests -> vectorized bit unpack
    raw = np.frombuffer(
        b"".join(hashlib.blake2b(f.encode("utf-8"), digest_size=8).digest() for f in features),
        dtype=np.uint8,
    ).reshape(-1, 8)
    bits = np.unpackbits(raw, axis=1).astype(np.int16)
    acc = (bits * 2 - 1).sum(axis=0)
    fp = 0
    for bit_idx, val in enumerate(acc):
        if val > 0:
            fp |= 1 << bit_idx
    return fp


def hamming_distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def _simhash_bands(fp: int, num_bands: int = 4) -> List[Tuple[int, int]]:
    """Split 64-bit SimHash into bands for sub-quadratic LSH candidate lookup."""
    width = 64 // num_bands
    mask = (1 << width) - 1
    return [(i, (fp >> (i * width)) & mask) for i in range(num_bands)]


def _make_provenance_ref(chunk: Dict[str, Any], score: float, sim_type: str) -> Dict[str, Any]:
    meta = chunk.get("metadata") or {}
    return {
        "chunk_id": chunk.get("chunk_id"),
        "document_id": chunk.get("document_id"),
        "doc_title": meta.get("doc_title") or chunk.get("document_id"),
        "source_type": chunk.get("source_type") or meta.get("source_type"),
        "section_number": chunk.get("section_number"),
        "page_number": chunk.get("page_number") or chunk.get("page_start"),
        "similarity_score": round(float(score), 4),
        "similarity_type": sim_type,
    }


def _link_canonical_provenance(
    chunks_col,
    canonical: Dict[str, Any],
    members: List[Dict[str, Any]],
    sim_type: str,
) -> None:
    """Attach `canonical_chunk_id` and `provenance_refs` without deleting any chunk."""
    canon_id = canonical["chunk_id"]
    all_refs = [_make_provenance_ref(canonical, 1.0, "CANONICAL")]
    for m in members:
        all_refs.append(m["provenance"])

    chunks_col.update_one(
        {"chunk_id": canon_id},
        {"$set": {"canonical_chunk_id": canon_id, "provenance_refs": all_refs}},
    )
    for m in members:
        chunks_col.update_one(
            {"chunk_id": m["chunk_id"]},
            {
                "$set": {
                    "canonical_chunk_id": canon_id,
                    "provenance_refs": [
                        _make_provenance_ref(canonical, m["similarity_score"], sim_type)
                    ],
                }
            },
        )


def detect_exact_duplicates(document_id: str) -> List[Dict[str, Any]]:
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]
    groups_col = db[Collections.DUPLICATE_GROUPS]

    our_chunks = list(
        chunks_col.find(
            {"document_id": document_id, "metadata.chunking_strategy": "structure_aware"},
            {"_id": 0, "embedding": 0},
        )
    )
    groups_created = []

    for chunk in our_chunks:
        content_hash = chunk.get("content_hash")
        if not content_hash:
            continue

        duplicates = list(
            chunks_col.find(
                {
                    "content_hash": content_hash,
                    "chunk_id": {"$ne": chunk["chunk_id"]},
                    "document_id": {"$ne": document_id},
                    "metadata.chunking_strategy": "structure_aware",
                },
                {"_id": 0, "embedding": 0},
            )
        )
        if not duplicates:
            continue

        if groups_col.find_one({"canonical_chunk_id": chunk["chunk_id"], "similarity_type": "EXACT"}):
            continue

        members = [
            {
                "chunk_id": d["chunk_id"],
                "document_id": d["document_id"],
                "similarity_score": 1.0,
                "provenance": _make_provenance_ref(d, 1.0, "EXACT"),
            }
            for d in duplicates
        ]
        group = {
            "group_id": str(uuid.uuid4()),
            "canonical_chunk_id": chunk["chunk_id"],
            "members": [{"chunk_id": m["chunk_id"], "document_id": m["document_id"], "similarity_score": 1.0} for m in members],
            "provenance_refs": [m["provenance"] for m in members],
            "similarity_type": "EXACT",
            "similarity_score": 1.0,
            "created_at": datetime.now(timezone.utc),
        }
        groups_col.insert_one(group)
        _link_canonical_provenance(chunks_col, chunk, members, "EXACT")
        groups_created.append(group)

    return groups_created


def detect_near_duplicates(
    document_id: str,
    threshold: float = NEAR_DUP_THRESHOLD,
    compare_against_all: bool = False,
) -> List[Dict[str, Any]]:
    """
    Fast SimHash-banded near-duplicate detection confirmed by RapidFuzz token-set ratio.
    """
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]
    groups_col = db[Collections.DUPLICATE_GROUPS]

    our_chunks = list(
        chunks_col.find(
            {"document_id": document_id, "metadata.chunking_strategy": "structure_aware"},
            {"_id": 0, "embedding": 0},
        )
    )
    if not compare_against_all or not our_chunks:
        return []

    other_chunks = list(
        chunks_col.find(
            {"document_id": {"$ne": document_id}, "metadata.chunking_strategy": "structure_aware"},
            {"_id": 0, "embedding": 0},
        )
    )
    if not other_chunks:
        return []

    # Build SimHash LSH index over other_chunks
    buckets: Dict[Tuple[int, int], List[Tuple[int, Dict[str, Any]]]] = defaultdict(list)
    for oc in other_chunks:
        text = oc.get("text") or ""
        if len(text) < 40:
            continue
        fp = compute_simhash(text)
        for band in _simhash_bands(fp):
            buckets[band].append((fp, oc))

    groups_created = []
    for our_c in our_chunks:
        text = our_c.get("text") or ""
        if len(text) < 40:
            continue
        fp = compute_simhash(text)
        candidates: Dict[str, Dict[str, Any]] = {}
        for band in _simhash_bands(fp):
            for other_fp, oc in buckets.get(band, []):
                if hamming_distance(fp, other_fp) <= SIMHASH_MAX_HAMMING:
                    candidates[oc["chunk_id"]] = oc

        near_dups = []
        for oc in candidates.values():
            if oc.get("content_hash") == our_c.get("content_hash"):
                continue  # Already handled by exact match
            score = _text_similarity(text, oc.get("text") or "")
            if score >= threshold:
                near_dups.append({
                    "chunk_id": oc["chunk_id"],
                    "document_id": oc["document_id"],
                    "similarity_score": round(score, 4),
                    "provenance": _make_provenance_ref(oc, score, "NEAR_DUPLICATE"),
                })

        if not near_dups:
            continue

        if groups_col.find_one({"canonical_chunk_id": our_c["chunk_id"], "similarity_type": "NEAR_DUPLICATE"}):
            continue

        best_score = max(d["similarity_score"] for d in near_dups)
        group = {
            "group_id": str(uuid.uuid4()),
            "canonical_chunk_id": our_c["chunk_id"],
            "members": [{"chunk_id": d["chunk_id"], "document_id": d["document_id"], "similarity_score": d["similarity_score"]} for d in near_dups],
            "provenance_refs": [d["provenance"] for d in near_dups],
            "similarity_type": "NEAR_DUPLICATE",
            "similarity_score": best_score,
            "created_at": datetime.now(timezone.utc),
        }
        groups_col.insert_one(group)
        _link_canonical_provenance(chunks_col, our_c, near_dups, "NEAR_DUPLICATE")
        groups_created.append(group)

    logger.info(f"SimHash near-duplicate detection: {len(groups_created)} groups for {document_id}")
    return groups_created


def detect_semantic_duplicates(
    document_id: str,
    threshold: float = SEMANTIC_THRESHOLD,
) -> List[Dict[str, Any]]:
    """Find semantically similar chunks via vectorized cosine similarity on embeddings."""
    db = get_sync_db()
    chunks_col = db[Collections.CHUNKS]
    groups_col = db[Collections.DUPLICATE_GROUPS]

    our_chunks = list(
        chunks_col.find(
            {"document_id": document_id, "embedding": {"$ne": None}, "metadata.chunking_strategy": "structure_aware"},
            {"_id": 0},
        )
    )
    if not our_chunks:
        return []

    other_chunks = list(
        chunks_col.find(
            {"document_id": {"$ne": document_id}, "embedding": {"$ne": None}, "metadata.chunking_strategy": "structure_aware"},
            {"_id": 0},
        )
    )
    if not other_chunks:
        return []

    dim = len(our_chunks[0]["embedding"])
    other_valid = [oc for oc in other_chunks if oc.get("embedding") and len(oc["embedding"]) == dim]
    if not other_valid:
        return []

    mat = np.asarray([oc["embedding"] for oc in other_valid], dtype=np.float32)
    norms = np.linalg.norm(mat, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    mat = mat / norms

    groups_created = []
    for our_c in our_chunks:
        vec = np.asarray(our_c["embedding"], dtype=np.float32)
        vn = float(np.linalg.norm(vec))
        if vn == 0:
            continue
        sims = mat @ (vec / vn)
        hit_idxs = np.where(sims >= threshold)[0]
        if len(hit_idxs) == 0:
            continue

        sem_dups = []
        for idx in hit_idxs:
            oc = other_valid[int(idx)]
            if oc.get("content_hash") == our_c.get("content_hash"):
                continue
            sc = float(sims[int(idx)])
            sem_dups.append({
                "chunk_id": oc["chunk_id"],
                "document_id": oc["document_id"],
                "similarity_score": round(sc, 4),
                "provenance": _make_provenance_ref(oc, sc, "SEMANTIC"),
            })
        if not sem_dups:
            continue

        if groups_col.find_one({"canonical_chunk_id": our_c["chunk_id"], "similarity_type": "SEMANTIC"}):
            continue

        best_score = max(d["similarity_score"] for d in sem_dups)
        group = {
            "group_id": str(uuid.uuid4()),
            "canonical_chunk_id": our_c["chunk_id"],
            "members": [{"chunk_id": d["chunk_id"], "document_id": d["document_id"], "similarity_score": d["similarity_score"]} for d in sem_dups],
            "provenance_refs": [d["provenance"] for d in sem_dups],
            "similarity_type": "SEMANTIC",
            "similarity_score": best_score,
            "created_at": datetime.now(timezone.utc),
        }
        groups_col.insert_one(group)
        _link_canonical_provenance(chunks_col, our_c, sem_dups, "SEMANTIC")
        groups_created.append(group)

    logger.info(f"Semantic duplicate detection: {len(groups_created)} groups for {document_id}")
    return groups_created


def run_full_duplicate_detection(document_id: str) -> Dict[str, int]:
    exact = detect_exact_duplicates(document_id)
    near = detect_near_duplicates(document_id, compare_against_all=True)
    semantic = detect_semantic_duplicates(document_id)
    return {
        "exact_groups": len(exact),
        "near_duplicate_groups": len(near),
        "semantic_groups": len(semantic),
    }
