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
        "doc_title": "RBI Financial Education — Raju and the ATM",
        "filename": "RBI_Raju_ATM.pdf",
        "source_type": "brochure",
        "document_type": "BROCHURE",
        "issuer": "Reserve Bank of India",
        "binding_status": "non_binding_guidance",
        "source_url": "https://www.rbi.org.in/financialeducation/content/ATM_English%20Final.pdf",
        "fallback_page": "https://www.rbi.org.in/financialeducation/",
        "publication_date": None,
        "effective_date": None,
        "version": None,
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
        "publication_date": "2025-11-28",
        "effective_date": "2025-11-28",
        "version": "RBI/DOR/2025-26/155",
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
        "version": "RBI/CEPD/2025-26/381",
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
        "source_url": "https://rbidocs.rbi.org.in/rdocs/notification/PDFs/CIRCULARKFS1504242AE2500BAF494C2A82442B0B642705C1.PDF",
        "fallback_page": "https://rbi.org.in/Scripts/NotificationUser.aspx?Id=12663&Mode=0",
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
        "source_url": "https://www.sebi.gov.in/sebi_data/attachdocs/dec-2021/1639140643172.pdf",
        "fallback_page": "https://www.sebi.gov.in/legal/circulars/dec-2021/circular-on-investor-charter-and-disclosure-of-investor-complaints-by-mutual-funds-on-their-websites-and-amfi-website-_54545.html",
        "publication_date": "2021-12-10",
        "effective_date": "2022-01-01",
        "version": "SEBI/HO/IMD-II/IMD-II_DOF10/P/CIR/2021/00677",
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


def run_fetch(verify_only: bool = False, supplemental: bool = False) -> Dict[str, Any]:
    extras = {"rbi_raju_atm_poster", "rbi_amend_kfs_2024", "sebi_mf_investor_charter"}
    catalog = [row for row in CATALOG if (row["id"] in extras) == supplemental]
    folder = CORPUS_DIR.with_name("supplemental") if supplemental else CORPUS_DIR
    manifest = folder / "manifest.json"
    from corpus import checked_documents
    if verify_only:
        docs = checked_documents(folder)
        logger.info("Verified %d PDF hashes", len(docs))
        return json.loads(manifest.read_text(encoding="utf-8"))
    previous = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    expected = {e["filename"]: e["sha256"] for e in previous.get("documents", []) if e.get("sha256")}
    folder.mkdir(parents=True, exist_ok=True)
    session = None
    entries: List[Dict[str, Any]] = []
    downloaded = 0
    blocked = 0

    for item in catalog:
        dest = folder / item["filename"]
        legacy = LEGACY_RBI_RAW / item["filename"]
        status = "missing"
        reason = None

        if not dest.exists() and legacy.exists() and legacy.stat().st_size > 2000:
            shutil.copy2(legacy, dest)
            logger.info(f"Reused verified local file: {item['filename']} ({dest.stat().st_size // 1024} KB)")

        if dest.exists() and dest.stat().st_size > 2000:
            status = "downloaded"
        elif not verify_only:
            session = session or _create_session()
            try:
                resp = session.get(item["source_url"], timeout=35)
                if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                    if dest.name in expected and hashlib.sha256(resp.content).hexdigest() != expected[dest.name]:
                        raise ValueError("New download does not match pinned SHA-256")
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

        if dest.name in expected and (not dest.exists() or _sha256(dest) != expected[dest.name]):
            raise ValueError(f"Missing or changed PDF: {dest.name}. Original manifest preserved.")
        if dest.exists() and not dest.read_bytes().startswith(b"%PDF"):
            raise ValueError(f"Invalid PDF: {dest.name}")
        if status == "downloaded":
            downloaded += 1
        else:
            blocked += 1

        entries.append({
            **item,
            "status": status,
            "block_reason": reason,
            "local_path": dest.name if dest.exists() else None,
            "sha256": _sha256(dest) if dest.exists() else None,
            "size_bytes": dest.stat().st_size if dest.exists() else 0,
        })

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "directory": "data/" + folder.name,
        "downloaded_count": downloaded,
        "blocked_count": blocked,
        "total_catalog_items": len(catalog),
        "documents": entries,
    }
    if not verify_only:
        manifest.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        logger.info(f"Wrote manifest: {manifest} ({downloaded} downloaded, {blocked} blocked/manual)")
    return payload


def main():
    parser = argparse.ArgumentParser(description="Fetch/verify real RBI & SEBI corpus into data/rbi_sebi_raw/")
    parser.add_argument("--verify", action="store_true", help="Only verify existing files without downloading")
    parser.add_argument("--supplemental", action="store_true", help="Use the separate three-document archive")
    args = parser.parse_args()
    run_fetch(verify_only=args.verify, supplemental=args.supplemental)


if __name__ == "__main__":
    main()
