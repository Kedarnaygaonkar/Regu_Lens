"""
Detection & Audit Export API routes.
GET  /detection/drift
GET  /detection/duplicates
POST /detection/duplicates/run
GET  /detection/export?format=markdown|json
"""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse

from app.database import Collections, get_sync_db
from app.detection.drift_detector import (
    build_audit_payload,
    render_audit_markdown,
    run_drift_check,
)
from app.detection.duplicate_detector import run_full_duplicate_detection

router = APIRouter(prefix="/detection", tags=["Detection"])


@router.get("/drift", summary="Run Guidance vs. Binding-Rule drift check")
def get_drift_report(persist: bool = Query(True)):
    return run_drift_check(persist=persist)


@router.get("/duplicates", summary="List detected duplicate groups")
def list_duplicates():
    db = get_sync_db()
    groups = list(db[Collections.DUPLICATE_GROUPS].find({}, {"_id": 0}))
    return {"groups": groups, "total": len(groups)}


@router.post("/duplicates/run", summary="Run duplicate detection across all documents")
def trigger_duplicate_detection():
    db = get_sync_db()
    doc_ids = [d["document_id"] for d in db[Collections.DOCUMENTS].find({}, {"document_id": 1})]
    totals = {"exact_groups": 0, "near_duplicate_groups": 0, "semantic_groups": 0}
    for did in doc_ids:
        res = run_full_duplicate_detection(did)
        for k in totals:
            totals[k] += res.get(k, 0)
    return {"documents_scanned": len(doc_ids), **totals}


@router.get("/export", summary="Export combined detection + evaluation audit report")
def export_audit_report(format: Literal["json", "markdown"] = Query("markdown")):
    payload = build_audit_payload()
    if format == "json":
        return JSONResponse(
            content=jsonable_encoder(payload),
            headers={"Content-Disposition": 'attachment; filename="regulens_audit_report.json"'},
        )
    md = render_audit_markdown(payload)
    return PlainTextResponse(
        content=md,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="regulens_audit_report.md"'},
    )
