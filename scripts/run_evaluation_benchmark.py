"""
Automated Real-Corpus Evaluation Runner: Baseline (500-token / 100-overlap Naive RAG)
vs. Structure-Aware + Version-Aware ReguLens (Hybrid Retrieval + Citation-Lock).

Ingests `data/rbi_sebi_raw/` into an isolated in-memory database (never mixes with
synthetic fixtures), runs deduplication & relationship auto-detection, evaluates all
15 cases in `data/rbi_eval/golden_rbi_eval.json`, and saves honest measured results
to `data/exports/evaluation_comparison.{json,md}`.
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

os.environ.setdefault("STORAGE_BACKEND", "mongomock")
os.environ.setdefault("MONGODB_DATABASE", "ReguLens_Eval")
os.environ.setdefault("EMBEDDING_PROVIDER", "local")
os.environ.setdefault("EMBEDDING_DIMENSIONS", "384")
os.environ.setdefault("LLM_PROVIDER", "local_extractive")
os.environ.setdefault("NAIVE_CHUNK_SIZE", "500")
os.environ.setdefault("NAIVE_CHUNK_OVERLAP", "100")
os.environ.setdefault("CITATION_MIN_SCORE", "0.22")

from app.config import get_settings
from app.database import Collections, get_sync_db, reset_clients, setup_indexes
from app.detection.duplicate_detector import detect_exact_duplicates, detect_near_duplicates
from app.detection.supersession_engine import auto_detect_and_link_relationships, create_relationship
from app.embeddings import get_configured_embedding_provider
from app.evaluation.evaluator import load_golden_rbi_cases, run_full_evaluation
from app.ingestion.pipeline import ingest_pdf
from app.models.document import DocumentCreate, DocumentStatus, DocumentType
from app.models.relationship import RelationshipType


def main():
    get_settings.cache_clear()
    reset_clients()
    setup_indexes()

    manifest_path = REPO_ROOT / "data" / "rbi_sebi_raw" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    emb = get_configured_embedding_provider()

    db = get_sync_db()
    ingested_by_id = {}
    t0 = time.perf_counter()

    for entry in manifest["documents"]:
        if entry["status"] != "downloaded" or not entry.get("local_path"):
            continue
        p = Path(entry["local_path"])
        if not p.exists():
            continue
        eff_dt = None
        pub_dt = None
        if entry.get("effective_date"):
            eff_dt = datetime.fromisoformat(entry["effective_date"])
        if entry.get("publication_date"):
            pub_dt = datetime.fromisoformat(entry["publication_date"])
        status = (
            DocumentStatus.GUIDANCE
            if entry["source_type"] in ("brochure", "poster", "annual_report")
            else DocumentStatus.CURRENT
        )
        doc_meta = DocumentCreate(
            title=entry["doc_title"],
            issuer=entry["issuer"],
            source=entry["source_type"],
            document_type=DocumentType(entry["document_type"]),
            source_type=entry["source_type"],
            binding_status=entry["binding_status"],
            source_url=entry.get("source_url"),
            original_filename=p.name,
            publication_date=pub_dt,
            effective_date=eff_dt,
            version=entry.get("version"),
            status=status,
        )
        res = ingest_pdf(str(p), doc_meta, embedding_provider=emb, enable_ocr=True)
        print(f"Ingested {p.name}: method={res.extraction_method}, sections={res.sections_created}, struct_chunks={res.chunks_created}, naive_chunks={res.naive_chunks_created}, elapsed={res.elapsed_seconds}s")
        ingested_by_id[entry["id"]] = res.document_id

    ingest_total_s = round(time.perf_counter() - t0, 2)

    # Link known consolidation relationship if both real PDFs are present
    if "rbi_md_business_conduct" in ingested_by_id and "rbi_circ_penal_charges_2023" in ingested_by_id:
        create_relationship(
            source_document_id=ingested_by_id["rbi_md_business_conduct"],
            target_document_id=ingested_by_id["rbi_circ_penal_charges_2023"],
            relationship_type=RelationshipType.CONSOLIDATES,
            confidence=0.95,
            effective_from=datetime(2025, 11, 28),
            evidence=["2025 Master Direction – Responsible Business Conduct consolidates penal charges & KFS rules."],
        )

    auto_rel = auto_detect_and_link_relationships()
    exact_groups = 0
    near_groups = 0
    for did in ingested_by_id.values():
        exact_groups += len(detect_exact_duplicates(did))
        near_groups += len(detect_near_duplicates(did, compare_against_all=True))

    cases = load_golden_rbi_cases()
    for c in cases:
        db[Collections.EVALUATION_CASES].update_one({"case_id": c["case_id"]}, {"$set": c}, upsert=True)

    summaries = run_full_evaluation(system="both", embedding_provider=emb, top_k=10)

    # Per-category breakdown for honest reporting
    per_cat = {}
    for sys_name, summary in summaries.items():
        by_type = {}
        case_types = {c["case_id"]: c["question_type"] for c in cases}
        for r in summary.results:
            qt = case_types.get(r.case_id, "OTHER")
            by_type.setdefault(qt, []).append(r.metrics.model_dump())
        per_cat[sys_name] = {
            qt: {
                "count": len(rows),
                "recall_at_k": round(sum(x["recall_at_k"] for x in rows) / len(rows), 4),
                "precision_at_k": round(sum(x["precision_at_k"] for x in rows) / len(rows), 4),
                "citation_accuracy": round(sum(x["citation_accuracy"] for x in rows) / len(rows), 4),
                "groundedness": round(sum(x["groundedness"] for x in rows) / len(rows), 4),
            }
            for qt, rows in sorted(by_type.items())
        }

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "corpus_docs": len(ingested_by_id),
        "sections": db[Collections.SECTIONS].count_documents({}),
        "structure_aware_chunks": db[Collections.CHUNKS].count_documents({"metadata.chunking_strategy": "structure_aware"}),
        "naive_chunks_500_100": db[Collections.CHUNKS].count_documents({"metadata.chunking_strategy": "naive"}),
        "ingest_total_seconds": ingest_total_s,
        "exact_duplicate_groups": exact_groups,
        "near_duplicate_groups": near_groups,
        "auto_links_processed": auto_rel["links_processed"],
        "evaluation_cases": len(cases),
        "summary": {
            name: {"total_cases": s.total_cases, "metrics": s.metrics.model_dump()}
            for name, s in summaries.items()
        },
        "per_category": per_cat,
    }

    exports_dir = REPO_ROOT / "data" / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    json_path = exports_dir / "evaluation_comparison.json"
    md_path = exports_dir / "evaluation_comparison.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    md = [
        "# ReguLens Evaluation: Baseline (500/100) vs. Structure-Aware + Version-Aware",
        "",
        f"- **Generated at**: {report['generated_at']}",
        f"- **Real Corpus**: {report['corpus_docs']} documents, {report['sections']} sections, {report['structure_aware_chunks']} structure-aware chunks, {report['naive_chunks_500_100']} baseline naive chunks (500 tok / 100 overlap)",
        f"- **Ingestion Time**: {report['ingest_total_seconds']}s",
        f"- **Duplicate Groups**: {exact_groups} exact, {near_groups} near-duplicate (SimHash + RapidFuzz)",
        f"- **Auto-Detected Relationship Links**: {auto_rel['links_processed']}",
        "",
        "## Overall Metrics (k=10, 15 real-corpus cases)",
        "",
        "| System | Recall@10 | Precision@10 | MRR | Groundedness | Answer Corr. | Citation Acc. | Supersession Acc. | Cross-Doc Acc. | Avg Latency (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in ("naive_rag", "regulens"):
        m = report["summary"][name]["metrics"]
        md.append(
            f"| {name} | {m['recall_at_k']:.2%} | {m['precision_at_k']:.2%} | {m['mrr']:.2%} | "
            f"{m['groundedness']:.2%} | {m['answer_correctness']:.2%} | {m['citation_accuracy']:.2%} | "
            f"{m['supersession_accuracy']:.2%} | {m['cross_document_accuracy']:.2%} | {m['latency_ms']:.1f} |"
        )
    md.extend(["", "## Per-Category Breakdown (ReguLens)", "", "| Category | Cases | Recall@10 | Precision@10 | Groundedness | Citation Acc. |", "|---|---:|---:|---:|---:|---:|"])
    for qt, stats in per_cat["regulens"].items():
        md.append(
            f"| {qt} | {stats['count']} | {stats['recall_at_k']:.2%} | {stats['precision_at_k']:.2%} | "
            f"{stats['groundedness']:.2%} | {stats['citation_accuracy']:.2%} |"
        )
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")

    print("\n" + "\n".join(md))
    print(f"\nSaved:\n  {json_path}\n  {md_path}")


if __name__ == "__main__":
    main()
