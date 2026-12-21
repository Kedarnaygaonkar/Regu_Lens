"""
Evaluation API routes.
POST /evaluation/run
GET  /evaluation/results
GET  /evaluation/cases
POST /evaluation/cases/seed   (loads golden real-RBI set from data/rbi_eval/golden_rbi_eval.json)
GET  /evaluation/export?format=markdown|json
"""
from __future__ import annotations

from typing import Literal, Optional

from fastapi import APIRouter, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse

from app.database import Collections, get_sync_db
from app.detection.drift_detector import build_audit_payload, render_audit_markdown
from app.embeddings import get_configured_embedding_provider
from app.evaluation.evaluator import load_golden_rbi_cases, run_full_evaluation
from app.models.evaluation import EvaluationRunRequest

router = APIRouter(prefix="/evaluation", tags=["Evaluation"])


@router.post("/run", summary="Run evaluation")
def run_evaluation(request: EvaluationRunRequest):
    """Run evaluation against 'regulens', 'naive_rag', or 'both'."""
    emb_provider = get_configured_embedding_provider()
    summaries = run_full_evaluation(
        system=request.system,
        case_ids=request.case_ids,
        embedding_provider=emb_provider,
        top_k=request.top_k,
    )
    return {
        sys_name: {
            "system_name": s.system_name,
            "total_cases": s.total_cases,
            "metrics": s.metrics.model_dump(),
        }
        for sys_name, s in summaries.items()
    }


@router.get("/results", summary="Get evaluation results")
def get_evaluation_results(
    system_name: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
):
    db = get_sync_db()
    filter_doc = {}
    if system_name:
        filter_doc["system_name"] = system_name

    results = list(
        db[Collections.EVALUATION_RESULTS]
        .find(filter_doc, {"_id": 0})
        .sort("created_at", -1)
        .skip(skip)
        .limit(limit)
    )
    total = db[Collections.EVALUATION_RESULTS].count_documents(filter_doc)
    return {"results": results, "total": total}


@router.get("/cases", summary="List evaluation cases")
def list_evaluation_cases():
    db = get_sync_db()
    cases = list(db[Collections.EVALUATION_CASES].find({}, {"_id": 0}))
    return {"cases": cases, "total": len(cases)}


@router.post("/cases/seed", summary="Seed golden real-RBI evaluation cases")
def seed_evaluation_cases():
    """Load the golden real-RBI Q&A + contradiction test set into MongoDB."""
    cases = load_golden_rbi_cases()
    if not cases:
        return {"inserted": 0, "updated": 0, "total": 0, "warning": "golden_rbi_eval.json not found"}

    db = get_sync_db()
    col = db[Collections.EVALUATION_CASES]
    inserted = 0
    updated = 0
    for case in cases:
        res = col.update_one({"case_id": case["case_id"]}, {"$set": case}, upsert=True)
        if res.upserted_id:
            inserted += 1
        else:
            updated += 1
    return {"inserted": inserted, "updated": updated, "total": len(cases)}


@router.get("/export", summary="Export evaluation + audit report as Markdown or JSON")
def export_evaluation(format: Literal["json", "markdown"] = Query("markdown")):
    payload = build_audit_payload()
    if format == "json":
        return JSONResponse(
            content=jsonable_encoder(payload),
            headers={"Content-Disposition": 'attachment; filename="regulens_evaluation_audit.json"'},
        )
    return PlainTextResponse(
        content=render_audit_markdown(payload),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="regulens_evaluation_audit.md"'},
    )
