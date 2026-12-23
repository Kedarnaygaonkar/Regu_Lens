"""
Batch Ingestion Script for Official RBI Documents into ReguLens.

Fixes the earlier broken route (/upload -> /documents/upload) and enum values
("Master Direction" -> "MASTER_DIRECTION", "ACTIVE" -> "CURRENT"), targets
`data/rbi_sebi_raw/`, reads `manifest.json` metadata when available, and supports
both API mode and direct pipeline mode (`--direct`).

Usage:
    python scripts/ingest_official_rbi_docs.py
    python scripts/ingest_official_rbi_docs.py --direct
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("rbi_ingest")

REPO_ROOT = Path(__file__).resolve().parent.parent
RBI_DIR = REPO_ROOT / "data" / "rbi_sebi_raw"
API_URL = "http://localhost:8000/documents/upload"
SUPPORTED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".txt"}


def _load_manifest_map(target_dir: Path) -> Dict[str, Dict[str, Any]]:
    manifest = target_dir / "manifest.json"
    if not manifest.exists():
        return {}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
        return {
            entry["filename"]: entry
            for entry in data.get("documents", [])
            if entry.get("filename")
        }
    except Exception as exc:
        logger.warning(f"Failed reading manifest.json: {exc}")
        return {}


def _infer_meta(path: Path, manifest_map: Dict[str, Dict[str, Any]]) -> Dict[str, str]:
    m = manifest_map.get(path.name, {})
    low = path.name.lower()
    if m:
        source_type = m.get("source_type", "circular")
        doc_type = m.get("document_type", source_type.upper())
        binding = m.get("binding_status") or ("non_binding_guidance" if source_type in ("brochure", "poster") else "binding")
        return {
            "title": m.get("doc_title") or path.stem.replace("_", " "),
            "source_type": source_type,
            "document_type": doc_type,
            "binding_status": binding,
            "source_url": m.get("url") or m.get("source_url") or "",
            "effective_date": m.get("effective_date") or "",
            "version": m.get("version") or "",
            "status": "GUIDANCE" if binding == "non_binding_guidance" else "CURRENT",
            "issuer": m.get("issuer") or "Reserve Bank of India",
            "publication_date": m.get("publication_date") or "",
        }
    if "poster" in low:
        source_type, doc_type, binding = "poster", "POSTER", "non_binding_guidance"
    elif "brochure" in low or "booklet" in low or "fame" in low or "beaware" in low:
        source_type, doc_type, binding = "brochure", "BROCHURE", "non_binding_guidance"
    elif "_md_" in low or "master_direction" in low:
        source_type, doc_type, binding = "master_direction", "MASTER_DIRECTION", "binding"
    else:
        source_type, doc_type, binding = "circular", "CIRCULAR", "binding"
    return {
        "title": path.stem.replace("_", " "),
        "source_type": source_type,
        "document_type": doc_type,
        "binding_status": binding,
        "source_url": "",
        "effective_date": "",
        "version": "",
        "status": "CURRENT",
    }


def ingest_via_api(file_path: Path, meta: Dict[str, str], api_url: str) -> bool:
    logger.info(f"Ingesting '{file_path.name}' ({meta['source_type']}) via {api_url}...")
    mime = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    try:
        with file_path.open("rb") as f:
            files = {"file": (file_path.name, f, mime)}
            data = {
                "title": meta["title"],
                "issuer": meta.get("issuer", "Reserve Bank of India"),
                "publication_date": meta.get("publication_date", ""),
                "document_type": meta["document_type"],
                "source_type": meta["source_type"],
                "binding_status": meta["binding_status"],
                "status": meta["status"],
                "source_url": meta["source_url"],
                "effective_date": meta["effective_date"],
                "version": meta["version"],
                "enable_ocr": "true",
            }
            resp = requests.post(api_url, files=files, data=data, timeout=180)
        if resp.status_code == 200:
            res = resp.json()
            logger.info(
                f"✓ {file_path.name}: method={res.get('extraction_method')}, "
                f"sections={res.get('sections_created')}, chunks={res.get('chunks_created')}, "
                f"dup={res.get('was_duplicate')} (id={res.get('document_id')})"
            )
            return True
        logger.error(f"API Error {resp.status_code}: {resp.text}")
        return False
    except Exception as exc:
        logger.error(f"Failed to ingest {file_path.name}: {exc}")
        return False


def ingest_direct(file_path: Path, meta: Dict[str, str]) -> bool:
    backend_dir = str(REPO_ROOT / "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)

    from app.database import setup_indexes
    from app.embeddings import get_configured_embedding_provider
    from app.ingestion.pipeline import ingest_pdf
    from app.models.document import DocumentCreate, DocumentStatus, DocumentType

    setup_indexes()
    eff_dt = None
    if meta["effective_date"]:
        try:
            eff_dt = datetime.fromisoformat(meta["effective_date"])
        except ValueError:
            pass

    doc_meta = DocumentCreate(
        title=meta["title"],
        issuer=meta.get("issuer", "Reserve Bank of India"),
        publication_date=datetime.fromisoformat(meta["publication_date"]) if meta.get("publication_date") else None,
        document_type=DocumentType(meta["document_type"]),
        source_type=meta["source_type"],
        binding_status=meta["binding_status"],
        source_url=meta["source_url"] or None,
        original_filename=file_path.name,
        effective_date=eff_dt,
        version=meta["version"] or None,
        status=DocumentStatus(meta["status"]),
    )
    emb = get_configured_embedding_provider()
    res = ingest_pdf(str(file_path), doc_meta, embedding_provider=emb, enable_ocr=True)
    if res.errors:
        logger.error(f"Direct ingest errors for {file_path.name}: {res.errors}")
        return False
    logger.info(
        f"✓ {file_path.name}: method={res.extraction_method}, sections={res.sections_created}, "
        f"chunks={res.chunks_created}, dup={res.was_duplicate} (id={res.document_id})"
    )
    return True


def main():
    parser = argparse.ArgumentParser(description="Ingest official RBI documents from data/rbi_sebi_raw/")
    parser.add_argument("--dir", type=str, default="", help="Source directory (default: data/rbi_sebi_raw)")
    parser.add_argument("--api-url", type=str, default=API_URL, help="Upload endpoint URL")
    parser.add_argument("--direct", action="store_true", help="Ingest directly via Python pipeline (skip HTTP)")
    parser.add_argument("--limit", type=int, default=0, help="Limit number of files")
    args = parser.parse_args()

    target_dir = Path(args.dir) if args.dir else RBI_DIR
    if not target_dir.exists():
        logger.error(f"Directory not found: {target_dir}")
        sys.exit(1)

    files: List[Path] = sorted(
        p for p in target_dir.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
    )
    if target_dir.resolve() in (RBI_DIR.resolve(), RBI_DIR.with_name("supplemental").resolve()):
        from corpus import checked_documents
        files = [Path(e["local_path"]) for e in checked_documents(target_dir)]
    if not files:
        logger.warning(f"No ingestible files in {target_dir}. Run scripts/download_rbi_docs.py first.")
        return

    if args.limit > 0:
        files = files[: args.limit]

    manifest_map = _load_manifest_map(target_dir)
    ok = 0
    for f in files:
        meta = _infer_meta(f, manifest_map)
        success = ingest_direct(f, meta) if args.direct else ingest_via_api(f, meta, args.api_url)
        if success:
            ok += 1
        if not args.direct:
            time.sleep(0.3)

    logger.info(f"Ingestion complete: {ok}/{len(files)} document(s) processed.")
    if ok != len(files):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
