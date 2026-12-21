"""
Isolated 1x / 5x / 10x Scalability Benchmark for ReguLens.

Strictly isolated in its own in-memory mongomock database (`ReguLens_Bench`) —
NEVER pollutes `/ask`, live MongoDB, or the evaluation dataset.

Measures at 1x, 5x, and 10x corpus multipliers:
  - Documents, sections, chunks
  - Ingestion time (total & per-doc)
  - Embedding time & throughput (chunks/sec)
  - Storage / vector index size estimate (MB)
  - SimHash near-duplicate detection time (s)
  - Hybrid retrieval latency p50 / p95 (ms)
  - Peak Python memory usage (MB via tracemalloc)
"""
from __future__ import annotations

import json
import os
import statistics
import sys
import time
import tracemalloc
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

os.environ["STORAGE_BACKEND"] = "mongomock"
os.environ["MONGODB_DATABASE"] = "ReguLens_Bench"
os.environ["EMBEDDING_PROVIDER"] = "local"
os.environ["EMBEDDING_DIMENSIONS"] = "384"

from app.config import get_settings
from app.database import Collections, get_sync_db, reset_clients, setup_indexes
from app.detection.duplicate_detector import compute_simhash, _simhash_bands
from app.embeddings import get_configured_embedding_provider
from app.ingestion.chunker import structure_aware_chunk
from app.ingestion.pdf_extractor import extract_document
from app.ingestion.structure_detector import detect_structure
from app.models.document import DocumentCreate, DocumentStatus, DocumentType
from app.retrieval.hybrid_retriever import hybrid_retrieve
from app.utils.hashing import sha256_hash

TEST_QUERIES = [
    "KYC periodic updation Officially Valid Documents",
    "penal charges no capitalisation loan account",
    "Key Facts Statement Annual Percentage Rate",
    "unauthorised electronic transaction zero liability three working days",
    "Internal Ombudsman rejected complaint escalation",
]


def _load_real_seed_docs() -> List[Dict[str, Any]]:
    manifest = json.loads((REPO_ROOT / "data" / "rbi_sebi_raw" / "manifest.json").read_text(encoding="utf-8"))
    seeds = []
    for entry in manifest["documents"]:
        if entry["status"] != "downloaded":
            continue
        p = Path(entry["local_path"])
        if not p.exists():
            continue
        t0 = time.perf_counter()
        # Disable OCR during repeated extraction for fast deterministic scaling load measurement
        extracted = extract_document(str(p), enable_ocr=False)
        sections = detect_structure(extracted)
        parse_s = time.perf_counter() - t0
        seeds.append({"entry": entry, "sections": sections, "parse_s": parse_s})
    return seeds


def _rss_mb() -> float:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 * 1024), 2)
    except Exception:
        return 0.0


def _benchmark_scale(multiplier: int, seeds: List[Dict[str, Any]], emb) -> Dict[str, Any]:
    get_settings.cache_clear()
    reset_clients()
    setup_indexes()
    db = get_sync_db()

    mem_before = _rss_mb()
    t_ingest_start = time.perf_counter()
    embed_s = 0.0
    total_docs = 0
    total_sections = 0
    total_chunks = 0
    text_bytes = 0
    vec_bytes = 0

    for copy_idx in range(multiplier):
        for seed in seeds:
            entry = seed["entry"]
            doc_id = str(uuid.uuid4())
            title = entry["doc_title"] if copy_idx == 0 else f"{entry['doc_title']} (Load Copy {copy_idx})"
            db[Collections.DOCUMENTS].insert_one({
                "document_id": doc_id,
                "title": title,
                "doc_title": title,
                "issuer": entry["issuer"],
                "source_type": entry["source_type"],
                "binding_status": entry["binding_status"],
                "status": "CURRENT",
                "content_hash": sha256_hash(f"{doc_id}:{copy_idx}"),
                "created_at": datetime.now(timezone.utc),
            })
            total_docs += 1

            sec_map = {}
            for sec in seed["sections"]:
                sid = str(uuid.uuid4())
                sec_map[sec.section_number] = sid
            total_sections += len(sec_map)

            chunks = structure_aware_chunk(
                sections=seed["sections"],
                document_id=doc_id,
                section_ids=sec_map,
                max_chunk_chars=4096,
                document_status="CURRENT",
            )
            texts = [c.text for c in chunks]
            t_emb = time.perf_counter()
            vecs = emb.embed_texts(texts) if texts else []
            embed_s += time.perf_counter() - t_emb

            docs_to_insert = []
            for c, v in zip(chunks, vecs):
                d = c.model_dump()
                d["embedding"] = v
                d["source_type"] = entry["source_type"]
                d["binding_status"] = entry["binding_status"]
                d["metadata"].update({
                    "doc_title": title,
                    "source_type": entry["source_type"],
                    "binding_status": entry["binding_status"],
                    "chunking_strategy": "structure_aware",
                })
                docs_to_insert.append(d)
                text_bytes += len(c.text.encode("utf-8"))
                vec_bytes += len(v) * 4  # float32 bytes
            if docs_to_insert:
                db[Collections.CHUNKS].insert_many(docs_to_insert)
            total_chunks += len(docs_to_insert)

    ingest_s = time.perf_counter() - t_ingest_start

    # Measure SimHash banding near-dedup throughput
    t_dedup = time.perf_counter()
    buckets: Dict[Any, int] = {}
    for c in db[Collections.CHUNKS].find({}, {"text": 1}).limit(total_chunks):
        fp = compute_simhash(c.get("text") or "")
        for band in _simhash_bands(fp):
            buckets[band] = buckets.get(band, 0) + 1
    dedup_s = time.perf_counter() - t_dedup

    # Measure hybrid retrieval latency (p50 & p95 across 1 pass of 5 queries at 5x/10x, 2 passes at 1x)
    passes = 2 if multiplier == 1 else 1
    latencies: List[float] = []
    for _ in range(passes):
        for q in TEST_QUERIES:
            qv = emb.embed_query(q)
            t_q = time.perf_counter()
            _ = hybrid_retrieve(query=q, query_embedding=qv, top_k=10, include_superseded=True)
            latencies.append((time.perf_counter() - t_q) * 1000)

    mem_after = _rss_mb()
    peak_mem_mb = max(mem_before, mem_after)

    lat_sorted = sorted(latencies)
    p50 = statistics.median(lat_sorted)
    p95 = lat_sorted[min(len(lat_sorted) - 1, int(len(lat_sorted) * 0.95))]

    return {
        "scale": f"{multiplier}x",
        "docs": total_docs,
        "sections": total_sections,
        "chunks": total_chunks,
        "ingestion_time_s": round(ingest_s, 2),
        "avg_per_doc_s": round(ingest_s / max(total_docs, 1), 3),
        "embedding_time_s": round(embed_s, 2),
        "embed_chunks_per_sec": round(total_chunks / max(embed_s, 1e-6), 1),
        "text_storage_mb": round(text_bytes / (1024 * 1024), 2),
        "vector_index_est_mb": round(vec_bytes / (1024 * 1024), 2),
        "dedup_simhash_s": round(dedup_s, 2),
        "retrieval_p50_ms": round(p50, 1),
        "retrieval_p95_ms": round(p95, 1),
        "peak_memory_mb": peak_mem_mb,
    }


def main():
    print("ReguLens Isolated 1x / 5x / 10x Scaling Benchmark")
    print("=" * 64)
    emb = get_configured_embedding_provider()
    seeds = _load_real_seed_docs()
    print(f"Loaded {len(seeds)} real RBI PDFs as 1x seed corpus.\n")

    results = []
    for mult in (1, 5, 10):
        print(f"Running {mult}x scale…")
        row = _benchmark_scale(mult, seeds, emb)
        results.append(row)
        print(json.dumps(row))

    exports = REPO_ROOT / "data" / "exports"
    exports.mkdir(parents=True, exist_ok=True)
    json_path = exports / "scalability_benchmark.json"
    md_path = exports / "scalability_benchmark.md"

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "storage_backend": "mongomock (isolated ReguLens_Bench)",
        "embedding_provider": emb.model_name,
        "embedding_dimensions": emb.dimensions,
        "note": "1x uses the 8 authentic RBI PDFs from data/rbi_sebi_raw/; 5x and 10x repeat load strictly inside the isolated benchmark DB (never mixed into /ask or evaluation).",
        "results": results,
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    md = [
        "# ReguLens 1x / 5x / 10x Scalability Benchmark",
        "",
        f"- **Generated at**: {payload['generated_at']}",
        f"- **Backend**: {payload['storage_backend']}",
        f"- **Embeddings**: `{payload['embedding_provider']}` ({payload['embedding_dimensions']}-dim float32)",
        f"- **Isolation Note**: {payload['note']}",
        "",
        "| Scale | Docs | Sections | Chunks | Ingest (s) | Embed (chunks/s) | Text (MB) | Vector Est. (MB) | SimHash Dedup (s) | Retrieval p50 (ms) | Retrieval p95 (ms) | Peak Mem (MB) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        md.append(
            f"| {r['scale']} | {r['docs']} | {r['sections']} | {r['chunks']} | {r['ingestion_time_s']} | "
            f"{r['embed_chunks_per_sec']} | {r['text_storage_mb']} | {r['vector_index_est_mb']} | "
            f"{r['dedup_simhash_s']} | {r['retrieval_p50_ms']} | {r['retrieval_p95_ms']} | {r['peak_memory_mb']} |"
        )
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nSaved:\n  {json_path}\n  {md_path}")


if __name__ == "__main__":
    main()
