"""
RBI Corpus Manifest & Checksum Verification Script.

Scans `data/rbi_raw/`, computes SHA-256 checksums for every PDF/image/text file,
verifies existing entries in `data/rbi_raw/manifest.json`, and prints missing
manual downloads.

Usage:
    python scripts/manifest_rbi_corpus.py
    python scripts/manifest_rbi_corpus.py --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parent.parent
RBI_RAW_DIR = REPO_ROOT / "data" / "rbi_raw"
MANIFEST_PATH = RBI_RAW_DIR / "manifest.json"
SUPPORTED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".txt"}


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def infer_metadata_from_filename(filename: str) -> Dict[str, str]:
    low = filename.lower()
    if "poster" in low:
        return {"source_type": "poster", "document_type": "POSTER", "binding_status": "non_binding_guidance"}
    if "brochure" in low or "booklet" in low or "fame" in low or "beaware" in low:
        return {"source_type": "brochure", "document_type": "BROCHURE", "binding_status": "non_binding_guidance"}
    if "_md_" in low or "master_direction" in low:
        return {"source_type": "master_direction", "document_type": "MASTER_DIRECTION", "binding_status": "binding"}
    return {"source_type": "circular", "document_type": "CIRCULAR", "binding_status": "binding"}


def build_or_verify_manifest(verify_only: bool = False) -> Dict[str, Any]:
    RBI_RAW_DIR.mkdir(parents=True, exist_ok=True)
    existing_by_file: Dict[str, Dict[str, Any]] = {}
    if MANIFEST_PATH.exists():
        data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
        for entry in data.get("documents", []):
            if entry.get("filename"):
                existing_by_file[entry["filename"]] = entry

    files = sorted(p for p in RBI_RAW_DIR.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS)
    documents: List[Dict[str, Any]] = []
    mismatches = 0

    for p in files:
        digest = sha256_file(p)
        prev = existing_by_file.get(p.name, {})
        inferred = infer_metadata_from_filename(p.name)
        checksum_ok = True
        if prev.get("sha256") and prev["sha256"] != digest:
            checksum_ok = False
            mismatches += 1
            print(f"[MISMATCH] {p.name}: expected {prev['sha256'][:12]}…, got {digest[:12]}…")
        else:
            print(f"[OK]       {p.name} ({p.stat().st_size // 1024} KB, sha256={digest[:12]}…)")

        documents.append({
            "id": prev.get("id") or p.stem.lower(),
            "doc_title": prev.get("doc_title") or p.stem.replace("_", " "),
            "filename": p.name,
            "source_type": prev.get("source_type") or inferred["source_type"],
            "document_type": prev.get("document_type") or inferred["document_type"],
            "binding_status": prev.get("binding_status") or inferred["binding_status"],
            "url": prev.get("url") or prev.get("source_url") or "",
            "effective_date": prev.get("effective_date") or "",
            "version": prev.get("version") or "",
            "status": "present",
            "checksum_ok": checksum_ok,
            "sha256": digest,
            "size_bytes": p.stat().st_size,
        })

    # Keep catalog items still awaiting manual download
    present_names = {p.name for p in files}
    missing = []
    for fname, entry in existing_by_file.items():
        if fname not in present_names:
            missing.append({**entry, "status": "manual_download_required"})

    payload = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "directory": str(RBI_RAW_DIR),
        "present_count": len(documents),
        "missing_count": len(missing),
        "checksum_mismatches": mismatches,
        "documents": documents + missing,
    }

    if not verify_only:
        MANIFEST_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nUpdated manifest: {MANIFEST_PATH} ({len(documents)} present, {len(missing)} missing, {mismatches} mismatches)")
    return payload


def main():
    parser = argparse.ArgumentParser(description="Build/verify SHA-256 manifest for data/rbi_raw/")
    parser.add_argument("--verify", action="store_true", help="Verify checksums without rewriting manifest.json")
    args = parser.parse_args()
    res = build_or_verify_manifest(verify_only=args.verify)
    if res["checksum_mismatches"] > 0:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
