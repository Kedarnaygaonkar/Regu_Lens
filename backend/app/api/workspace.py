"""Read-only research views. Never expose filesystem paths or query text."""
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from app.config import get_settings
from app.database import Collections, get_sync_db

router = APIRouter(tags=["Research workspace"])


@router.get("/workspace/activity")
def activity():
    rows = list(get_sync_db()[Collections.QUERY_LOGS].find(
        {}, {"_id": 0, "latency": 1, "abstained": 1, "created_at": 1}
    ).sort("_id", -1).limit(100))
    times = sorted(r["latency"] for r in rows if isinstance(r.get("latency"), (int, float)))
    return {
        "requests": len(rows),
        "abstained": sum(bool(r.get("abstained")) for r in rows),
        "median": median(times) if times else None,
        "p95": times[ceil(.95 * len(times))-1] if times else None,
        "latencies": [r["latency"] for r in reversed(rows) if isinstance(r.get("latency"), (int, float))],
    }


@router.get("/documents/{document_id}/original", response_class=Response)
def original_pdf(document_id: str):
    doc = get_sync_db()[Collections.DOCUMENTS].find_one(
        {"document_id": document_id}, {"file_path": 1, "content_hash": 1})
    missing = HTTPException(404, "No original PDF is available for this document.")
    if not doc or not doc.get("file_path"):
        raise missing
    try:
        root = Path(get_settings().upload_dir).resolve(strict=True)
        path = Path(doc["file_path"]).resolve(strict=True)
        if path.parent != root or path.suffix.lower() != ".pdf" or not path.is_file():
            raise missing
        with path.open("rb") as stream:
            data = stream.read(32 * 1024 * 1024 + 1)
    except (OSError, ValueError, RuntimeError):
        raise missing from None
    if len(data) > 32 * 1024 * 1024:
        raise HTTPException(413, "Original exceeds the viewer limit.")
    if not data.startswith(b"%PDF") or sha256(data).hexdigest() != doc.get("content_hash"):
        raise HTTPException(409, "Original PDF does not match the indexed document.")
    return Response(data, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="regulens-source.pdf"',
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
    })
