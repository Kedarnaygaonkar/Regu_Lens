"""
Official RBI Document Downloader & Manifest Builder for ReguLens.

Downloads authentic Reserve Bank of India (RBI) documents into `data/rbi_raw/`:
  - Financial literacy brochures/booklets (e.g., BE(A)WARE, FAME)
  - Master Directions (e.g., KYC, Internal Ombudsman, Responsible Business Conduct)
  - Lending & Fair Practices circulars (e.g., KFS / APR, Penal Charges, Customer Liability)

Also writes `data/rbi_raw/manifest.json` with SHA-256 checksums and metadata
(`doc_title`, `source_type`, `binding_status`, `source_url`, `effective_date`, `version`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import requests

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("rbi_downloader")

REPO_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_DIR = REPO_ROOT / "data" / "rbi_raw"

CURATED_RBI_DOCS: List[Dict[str, str]] = [
    # ── Non-binding Financial Literacy Brochures / Booklets ──────────────────
    {
        "id": "beaware_booklet",
        "doc_title": "RBI BE(A)WARE — A Booklet on Modus Operandi of Financial Frauds",
        "filename": "RBI_Brochure_BEAWARE_Financial_Frauds.pdf",
        "source_type": "brochure",
        "document_type": "BROCHURE",
        "binding_status": "non_binding_guidance",
        "url": "https://rbidocs.rbi.org.in/rdocs/content/pdfs/BEAWARE07032022.pdf",
        "effective_date": "2022-03-07",
        "version": "RBI/BEAWARE/2022",
        "category": "brochure",
    },
    {
        "id": "fame_booklet",
        "doc_title": "RBI Financial Awareness Messages (FAME) Booklet — English",
        "filename": "RBI_Brochure_FAME_Financial_Awareness_Messages.pdf",
        "source_type": "brochure",
        "document_type": "BROCHURE",
        "binding_status": "non_binding_guidance",
        "url": "https://rbidocs.rbi.org.in/rdocs/content/pdfs/FAME13102023.pdf",
        "fallback_page": "https://www.rbi.org.in/commonman/English/Scripts/fame.aspx",
        "effective_date": "2023-10-13",
        "version": "RBI/FAME/2023",
        "category": "brochure",
    },
    # ── Binding Master Directions ─────────────────────────────────────────────
    {
        "id": "kyc_md",
        "doc_title": "RBI Master Direction — Know Your Customer (KYC)",
        "filename": "RBI_MD_Know_Your_Customer_KYC.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/169MD.PDF",
        "fallback_page": "https://www.rbi.org.in/Scripts/MasterDirections.aspx?id=11566",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/169",
        "category": "kyc",
    },
    {
        "id": "internal_ombudsman_banks",
        "doc_title": "RBI Master Direction — Internal Ombudsman (Commercial Banks)",
        "filename": "RBI_MD_Internal_Ombudsman_Commercial_Banks.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/380MD14012026DAD56B73DC944F02AEA4530EC779AD7F.PDF",
        "effective_date": "2026-01-14",
        "version": "RBI/CEPD/2025-26/381",
        "category": "consumer_protection",
    },
    {
        "id": "credit_debit_cards_md",
        "doc_title": "RBI Master Direction — Credit Card and Debit Card: Issuance and Conduct",
        "filename": "RBI_MD_Credit_and_Debit_Cards.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/155MD.PDF",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/155",
        "category": "cards",
    },
    {
        "id": "business_conduct_md",
        "doc_title": "RBI Master Direction — Responsible Business Conduct",
        "filename": "RBI_MD_Responsible_Business_Conduct.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/170MD.PDF",
        "effective_date": "2025-11-28",
        "version": "RBI/MD/170",
        "category": "fair_practices",
    },
    # ── Binding Lending / Fair Practices / Customer Protection Circulars ──────
    {
        "id": "kfs_circular_2024",
        "doc_title": "RBI Circular — Key Facts Statement (KFS) for Loans & Advances",
        "filename": "RBI_Circular_2024_Key_Facts_Statement_KFS.pdf",
        "source_type": "circular",
        "document_type": "CIRCULAR",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT18KFS15042024.PDF",
        "fallback_page": "https://rbi.org.in/Scripts/NotificationUser.aspx?Id=12636&Mode=0",
        "effective_date": "2024-04-15",
        "version": "RBI/2024-25/18",
        "category": "lending",
    },
    {
        "id": "penal_charges_2023",
        "doc_title": "RBI Circular — Fair Lending Practice: Penal Charges in Loan Accounts",
        "filename": "RBI_Circular_2023_Penal_Charges_in_Loan_Accounts.pdf",
        "source_type": "circular",
        "document_type": "CIRCULAR",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/FAIRLENDINGPRACTICE1B9DBE75410B4DA881E6EF953304B6F7.PDF",
        "fallback_page": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12527&Mode=0",
        "effective_date": "2023-08-18",
        "version": "RBI/2023-24/53",
        "category": "fair_practices",
    },
    {
        "id": "penal_charges_extension_2023",
        "doc_title": "RBI Circular — Penal Charges Extension of Timeline",
        "filename": "RBI_Circular_2023_Penal_Charges_Timeline_Extension.pdf",
        "source_type": "circular",
        "document_type": "CIRCULAR",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT10229122023.PDF",
        "effective_date": "2023-12-29",
        "version": "RBI/2023-24/102",
        "category": "fair_practices",
    },
    {
        "id": "customer_liability_2017",
        "doc_title": "RBI Circular — Customer Protection: Limiting Liability in Unauthorised Electronic Banking Transactions",
        "filename": "RBI_Circular_2017_Customer_Liability_Unauthorised_Electronic.pdf",
        "source_type": "circular",
        "document_type": "CIRCULAR",
        "binding_status": "binding",
        "url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NOTI15D620D2C4D2CA4A33AABC928CA6204B19.PDF",
        "fallback_page": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=11040&Mode=0",
        "effective_date": "2017-07-06",
        "version": "RBI/2017-18/15",
        "category": "consumer_protection",
    },
]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def create_rbi_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,text/html,application/xhtml+xml,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
    })
    try:
        session.get("https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx", timeout=15)
    except Exception as exc:
        logger.warning(f"Session prime warning: {exc}")
    return session


def download_file(session: requests.Session, url: str, dest_path: Path) -> bool:
    if dest_path.exists() and dest_path.stat().st_size > 2000:
        logger.info(f"Already present: {dest_path.name} ({dest_path.stat().st_size // 1024} KB)")
        return True
    try:
        resp = session.get(url, timeout=30)
        if resp.status_code != 200:
            logger.warning(f"HTTP {resp.status_code} for {url}")
            return False
        content = resp.content
        if not (content.startswith(b"%PDF") or content[:4] in (b"\x89PNG", b"\xff\xd8\xff\xe0", b"\xff\xd8\xff\xe1")):
            logger.warning(f"Non-PDF/image response for {dest_path.name} (starts with {content[:16]!r})")
            return False
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        dest_path.write_bytes(content)
        logger.info(f"✓ Downloaded: {dest_path.name} ({len(content) // 1024} KB)")
        return True
    except Exception as exc:
        logger.warning(f"Download error for {url}: {exc}")
        return False


def write_manifest(out_dir: Path, results: List[Dict]) -> Path:
    manifest_path = out_dir / "manifest.json"
    payload = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "directory": str(out_dir),
        "total_catalog_items": len(results),
        "downloaded_count": sum(1 for r in results if r["status"] == "downloaded"),
        "documents": results,
    }
    manifest_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    logger.info(f"Wrote manifest: {manifest_path}")
    return manifest_path


def main():
    parser = argparse.ArgumentParser(description="Download official RBI documents into data/rbi_raw/")
    parser.add_argument("--all", action="store_true", help="Download all curated documents")
    parser.add_argument("--count", type=int, default=10, help="Max items to download")
    parser.add_argument("--category", type=str, default="", help="Filter by category")
    parser.add_argument("--output-dir", type=str, default="", help="Output directory (default: data/rbi_raw)")
    args = parser.parse_args()

    out_dir = Path(args.output_dir) if args.output_dir else OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    items = CURATED_RBI_DOCS
    if args.category:
        items = [d for d in items if args.category.lower() in d["category"].lower() or args.category.lower() in d["source_type"].lower()]
    if not args.all:
        items = items[: args.count]

    session = create_rbi_session()
    manifest_entries: List[Dict] = []
    ok = 0

    for item in items:
        dest = out_dir / item["filename"]
        success = download_file(session, item["url"], dest)
        entry = {
            **item,
            "local_path": str(dest) if dest.exists() else None,
            "status": "downloaded" if success and dest.exists() else "manual_download_required",
            "sha256": _sha256_file(dest) if dest.exists() else None,
            "size_bytes": dest.stat().st_size if dest.exists() else 0,
        }
        if success:
            ok += 1
        manifest_entries.append(entry)
        time.sleep(0.5)

    write_manifest(out_dir, manifest_entries)
    print(f"\nDownloaded/verified {ok}/{len(items)} RBI document(s) in {out_dir}")


if __name__ == "__main__":
    main()
