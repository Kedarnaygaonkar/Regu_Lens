"""Read-only research views. Never expose filesystem paths or query text."""
import re
from itertools import combinations
from threading import BoundedSemaphore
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


# Discovery only. These matches never enter the relationship collection or version resolver.


_TOPIC = re.compile(
    r"\b(?:penal charges|internal ombudsman|credit cards?|debit cards?|"
    r"know your customer|KYC|V-CIP|outsourcing|complaint management system|"
    r"financial literacy|unauthori[zs]ed electronic transactions?|customer liability|"
    r"phishing|one[ -]time password|OTP|monetary policy|digital payments?|"
    r"customer due diligence|negative amorti[sz]ation|financial inclusion)\b", re.I)
_ALIAS = {"know your customer": "kyc", "one-time password": "otp", "one time password": "otp",
          "negative amortization": "negative amortisation"}
_OCR = BoundedSemaphore(1)


@router.get("/workspace/topics")
def topic_links():
    db = get_sync_db()
    docs = list(db[Collections.DOCUMENTS].find({}, {"document_id": 1, "title": 1}))
    ids = {d["document_id"] for d in docs}
    # Match the distinctive title of a direction, never just its acronym.
    titles = {}
    for d in docs:
        title = d.get("title") or ""
        if "master direction" in title.lower():
            key = re.sub(r" \([^()]+\)$", "", title.split("—")[-1]).strip().lower()
            if len(key) >= 12:
                titles.setdefault(key, []).append(d["document_id"])
    mentions = {}
    named = re.compile(r"\bCommercial Banks\s*[-–—]\s*([^()]{8,120}?)\)\s+Directions?,?\s+\d{4}\b", re.I)
    by_topic = {}
    fields = {"document_id": 1, "text": 1, "page_start": 1, "page_number": 1}
    query = {"chunk_type": {"$nin": ["reference", "REFERENCE"]}}
    for chunk in db[Collections.CHUNKS].find(query, fields).sort("_id", 1):
        doc = chunk.get("document_id")
        page = chunk.get("page_start") or chunk.get("page_number")
        if doc not in ids or not page:
            continue
        text = " ".join((chunk.get("text") or "").split())
        for mention in named.finditer(text):
            targets = titles.get(mention[1].strip().lower(), [])
            if len(targets) == 1 and targets[0] != doc and len(mentions) < 500:
                target = targets[0]
                mentions.setdefault((doc, target), dict(
                    relationship_id=f"mention:{doc}:{target}", relationship_type="TITLE_MENTION",
                    source_document_id=doc, target_document_id=target,
                    mention=dict(document_id=doc, page=page, exact_snippet=mention[0])))
        for match in _TOPIC.finditer(text):
            key = match[0].lower()
            if key.endswith(("cards", "payments", "transactions")):
                key = key[:-1]
            group = by_topic.setdefault(_ALIAS.get(key, key), {})
            if doc not in group:
                group[doc] = dict(document_id=doc, page=page,
                                  exact_snippet=text[max(0, match.start()-48):match.end()+55])
    pairs = {}
    limited = False
    for topic, sources in sorted(by_topic.items()):
        for a, b in combinations(sorted(sources), 2):
            if (a, b) not in pairs and len(pairs) >= 500:
                limited = True
                break
            pairs.setdefault((a, b), []).append(dict(topic=topic, quotes=[sources[a], sources[b]]))
    return {"limited": limited or len(mentions) >= 500, "mentions": list(mentions.values()), "edges": [
        dict(relationship_id=f"topic:{a}:{b}", relationship_type="SHARED_TOPIC",
             source_document_id=a, target_document_id=b, matches=matches)
        for (a, b), matches in pairs.items()
    ]}


@router.get("/documents/{document_id}/ocr/{page}")
def page_words(document_id: str, page: int):
    """Read a single hash-verified page on demand. Coordinates are fractions of page size."""
    import pymupdf
    from PIL import Image
    from app.ingestion.pdf_extractor import _configure_tesseract
    if not _configure_tesseract():
        raise HTTPException(503, "OCR unavailable.")
    import pytesseract
    if not _OCR.acquire(blocking=False):
        raise HTTPException(429, "OCR busy. Try again shortly.")
    try:
        with pymupdf.open(stream=original_pdf(document_id).body, filetype="pdf") as pdf:
            if not 1 <= page <= len(pdf):
                raise HTTPException(404, "Unknown page.")
            sheet = pdf[page-1]
            scale = min(3, 2400 / max(sheet.rect.width, sheet.rect.height, 1))
            pix = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
            image = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        data = pytesseract.image_to_data(image, config="--psm 6", timeout=20,
                                         output_type=pytesseract.Output.DICT)
        return [dict(text=word, x=data["left"][i]/pix.width, y=data["top"][i]/pix.height,
                     w=data["width"][i]/pix.width, h=data["height"][i]/pix.height)
                for i, word in enumerate(data["text"]) if word.strip()]
    except (RuntimeError, ValueError, OSError) as exc:
        raise HTTPException(422, "Unable to read this page.") from exc
    finally:
        _OCR.release()
