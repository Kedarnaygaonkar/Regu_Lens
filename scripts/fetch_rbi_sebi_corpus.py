"""
Repeatable Real RBI & SEBI Corpus Fetcher, Manifest & Checksum Script.

Populates `data/rbi_sebi_raw/` with official financial/regulatory documents across
source types:
  brochure | poster | master_direction | circular | amendment |
  sebi_circular | annual_report | policy | product_terms

Reuses verified local PDFs already present in `data/rbi_raw/` and fetches additional
official RBI & SEBI PDFs. Any URL blocked by network/auth/404 is explicitly logged
in `data/rbi_sebi_raw/manifest.json` with `status: "blocked_manual_required"`.

Usage:
    python scripts/fetch_rbi_sebi_corpus.py
    python scripts/fetch_rbi_sebi_corpus.py --verify
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import requests

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s", datefmt="%H:%M:%S")
logger = logging.getLogger("rbi_sebi_fetch")

REPO_ROOT = Path(__file__).resolve().parent.parent
LEGACY_RBI_RAW = REPO_ROOT / "data" / "rbi_raw"
CORPUS_DIR = REPO_ROOT / "data" / "rbi_sebi_raw"
MANIFEST_PATH = CORPUS_DIR / "manifest.json"

CATALOG: List[Dict[str, str]] = [
    # ── RBI Brochures / Booklets (non-binding guidance) ───────────────────────
    {
        "id": "rbi_beaware_brochure",
        "doc_title": "RBI BE(A)WARE — A Booklet on Modus Operandi of Financial Frauds",
        "filename": "RBI_Brochure_BEAWARE_Financial_Frauds.pdf",
        "source_type": "brochure",
        "document_type": "BROCHURE",
        "issuer": "Reserve Bank of India",
        "binding_status": "non_binding_guidance",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/content/pdfs/BEAWARE07032022.pdf",
        "publication_date": "2022-03-07",
        "effective_date": "2022-03-07",
        "version": "RBI/BEAWARE/2022",
    },
    # ── RBI Financial Literacy Comic / Poster (non-binding guidance) ──────────
    {
        "id": "rbi_raju_atm_poster",
        "doc_title": "RBI Financial Literacy — Raju and the Friendly ATM",
        "filename": "RBI_Poster_Raju_Friendly_ATM.pdf",
        "source_type": "poster",
        "document_type": "POSTER",
        "issuer": "Reserve Bank of India",
        "binding_status": "non_binding_guidance",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/content/pdfs/RAJUANDTHEFRIENDLYATM06122013.pdf",
        "fallback_page": "https://www.rbi.org.in/financialeducation/",
        "publication_date": "2013-12-06",
        "effective_date": "2013-12-06",
        "version": "RBI/FLW/RAJU-01",
    },
    # ── RBI Master Directions (binding) ───────────────────────────────────────
    {
        "id": "rbi_md_kyc",
        "doc_title": "RBI Master Direction — Know Your Customer (KYC)",
        "filename": "RBI_MD_Know_Your_Customer_KYC.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/169MD.PDF",
        "publication_date": "2025-11-28",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/169",
    },
    {
        "id": "rbi_md_business_conduct",
        "doc_title": "RBI Master Direction — Responsible Business Conduct",
        "filename": "RBI_MD_Responsible_Business_Conduct.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/170MD.PDF",
        "publication_date": "2025-11-28",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/170",
    },
    {
        "id": "rbi_md_cards",
        "doc_title": "RBI Master Direction — Credit Card and Debit Card: Issuance and Conduct",
        "filename": "RBI_MD_Credit_and_Debit_Cards.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/155MD.PDF",
        "publication_date": "2024-03-07",
        "effective_date": "2024-03-07",
        "version": "RBI/MD/155",
    },
    {
        "id": "rbi_md_internal_ombudsman",
        "doc_title": "RBI Master Direction — Internal Ombudsman (Commercial Banks)",
        "filename": "RBI_MD_Internal_Ombudsman_Commercial_Banks.pdf",
        "source_type": "master_direction",
        "document_type": "MASTER_DIRECTION",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/380MD14012026DAD56B73DC944F02AEA4530EC779AD7F.PDF",
        "publication_date": "2026-01-14",
        "effective_date": "2026-01-14",
        "version": "RBI/MD/380/2026",
    },
    {
        "id": "rbi_md_outsourcing",
        "doc_title": "RBI Master Direction — Managing Risks in Outsourcing of Financial Services",
        "filename": "RBI_MD_Managing_Risks_in_Outsourcing.pdf",
        "source_type": "policy",
        "document_type": "POLICY_DOCUMENT",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/171MD.PDF",
        "publication_date": "2025-11-28",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/171",
    },
    # ── RBI Annual Report / Banking Publication ───────────────────────────────
    {
        "id": "rbi_annual_report_2025",
        "doc_title": "RBI Annual Report 2024-25 — Chapter I: Assessment and Prospects",
        "filename": "RBI_Annual_Report_2024_25_Assessment_Prospects.pdf",
        "source_type": "annual_report",
        "document_type": "ANNUAL_REPORT",
        "issuer": "Reserve Bank of India",
        "binding_status": "non_binding_guidance",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/AnnualReport/PDFs/01ASSESSMENT290520252C1E3001DF03471CA4DB97E69C306E2F.PDF",
        "publication_date": "2025-05-29",
        "effective_date": "2025-05-29",
        "version": "RBI/AR/2024-25/CH1",
    },
    # ── RBI Circulars / Amendments (may require manual download if portal blocks) ──
    {
        "id": "rbi_circ_penal_charges_2023",
        "doc_title": "RBI Circular — Fair Lending Practice: Penal Charges in Loan Accounts",
        "filename": "RBI_Circular_2023_Penal_Charges_in_Loan_Accounts.pdf",
        "source_type": "circular",
        "document_type": "CIRCULAR",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/FAIRLENDINGPRACTICE1B9DBE75410B4DA881E6EF953304B6F7.PDF",
        "fallback_page": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12527&Mode=0",
        "publication_date": "2023-08-18",
        "effective_date": "2024-04-01",
        "version": "RBI/2023-24/53",
    },
    {
        "id": "rbi_amend_kfs_2024",
        "doc_title": "RBI Circular — Key Facts Statement (KFS) for Loans & Advances",
        "filename": "RBI_Circular_2024_Key_Facts_Statement_KFS.pdf",
        "source_type": "amendment",
        "document_type": "AMENDMENT",
        "issuer": "Reserve Bank of India",
        "binding_status": "binding",
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/NT18KFS15042024.PDF",
        "fallback_page": "https://rbi.org.in/Scripts/NotificationUser.aspx?Id=12636&Mode=0",
        "publication_date": "2024-04-15",
        "effective_date": "2024-10-01",
        "version": "RBI/2024-25/18",
    },
    # ── SEBI Circulars ────────────────────────────────────────────────────────
    {
        "id": "sebi_mf_investor_charter",
        "doc_title": "SEBI Circular — Investor Charter and Disclosure Norms for Mutual Funds",
        "filename": "SEBI_Circular_Investor_Charter_Mutual_Funds.pdf",
        "source_type": "sebi_circular",
        "document_type": "SEBI_CIRCULAR",
        "issuer": "SEBI",
        "binding_status": "binding",
        "source_url": "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2021/1639129043726.pdf",
        "fallback_page": "https://www.sebi.gov.in/legal/master-circulars/jun-2024/master-circular-for-mutual-funds_84441.html",
        "publication_date": "2021-12-10",
        "effective_date": "2022-01-01",
        "version": "SEBI/HO/IMD-II/DOF10/P/CIR/2021/00677",
    },
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _create_session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "application/pdf,*/*;q=0.8",
        "Referer": "https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx",
    })
    try:
        s.get("https://www.rbi.org.in/Scripts/BS_ViewMasDirections.aspx", timeout=15)
    except Exception:
        pass
    return s


def run_fetch(verify_only: bool = False) -> Dict[str, Any]:
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    session = None if verify_only else _create_session()
    entries: List[Dict[str, Any]] = []
    downloaded = 0
    blocked = 0

    for item in CATALOG:
        dest = CORPUS_DIR / item["filename"]
        legacy = LEGACY_RBI_RAW / item["filename"]
        status = "missing"
        reason = None

        if not dest.exists() and legacy.exists() and legacy.stat().st_size > 2000:
            shutil.copy2(legacy, dest)
            logger.info(f"Reused verified local file: {item['filename']} ({dest.stat().st_size // 1024} KB)")

        if dest.exists() and dest.stat().st_size > 2000:
            status = "downloaded"
        elif not verify_only and session is not None:
            try:
                resp = session.get(item["source_url"], timeout=35)
                if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                    dest.write_bytes(resp.content)
                    status = "downloaded"
                    logger.info(f"✓ Downloaded: {item['filename']} ({len(resp.content) // 1024} KB)")
                else:
                    status = "blocked_manual_required"
                    reason = f"HTTP {resp.status_code} (non-PDF or challenge response)"
                    logger.warning(f"Blocked/skipped {item['filename']}: {reason}")
            except Exception as exc:
                status = "blocked_manual_required"
                reason = str(exc)
                logger.warning(f"Blocked/failed {item['filename']}: {exc}")
            time.sleep(0.5)
        else:
            status = "blocked_manual_required"
            reason = "Not present locally"

        if status == "downloaded":
            downloaded += 1
        else:
            blocked += 1

        entries.append({
            **item,
            "status": status,
            "block_reason": reason,
            "local_path": str(dest) if dest.exists() else None,
            "sha256": _sha256(dest) if dest.exists() else None,
            "size_bytes": dest.stat().st_size if dest.exists() else 0,
        })

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "directory": str(CORPUS_DIR),
        "downloaded_count": downloaded,
        "blocked_count": blocked,
        "total_catalog_items": len(CATALOG),
        "documents": entries,
    }
    if not verify_only:
        MANIFEST_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        logger.info(f"Wrote manifest: {MANIFEST_PATH} ({downloaded} downloaded, {blocked} blocked/manual)")
    return payload


def main():
    parser = argparse.ArgumentParser(description="Fetch/verify real RBI & SEBI corpus into data/rbi_sebi_raw/")
    parser.add_argument("--verify", action="store_true", help="Only verify existing files without downloading")
    args = parser.parse_args()
    run_fetch(verify_only=args.verify)


if __name__ == "__main__":
    main()
