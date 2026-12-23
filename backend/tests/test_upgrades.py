"""Tests for ReguLens upgrades: RBI metadata, OCR fallback, citation-locked RAG,
AMENDS/SUPERSEDES/CLARIFIES + effective_from, drift check, golden eval, and audit export.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

# Ensure isolated in-memory mongomock & local deterministic embeddings/extractive RAG
os.environ["STORAGE_BACKEND"] = "mongomock"
os.environ["MONGODB_DATABASE"] = "ReguLens_Test"
os.environ["EMBEDDING_PROVIDER"] = "local"
os.environ["EMBEDDING_DIMENSIONS"] = "128"
os.environ["LLM_PROVIDER"] = "local_extractive"
os.environ["CITATION_MIN_SCORE"] = "0.22"


@pytest.fixture(scope="module")
def client():
    from app.config import get_settings
    from app.database import reset_clients
    get_settings.cache_clear()
    reset_clients()

    from app.main import app
    with TestClient(app) as c:
        yield c


class TestEndToEndRBIWorkflow:
    def test_ingest_binding_circular_and_brochure_and_drift_check(self, client, tmp_path):
        # 1. Binding circular
        circ_path = tmp_path / "penal_charges_circular.txt"
        circ_path.write_text(
            "1 PENAL CHARGES IN LOAN ACCOUNTS\n"
            "Penalty for non-compliance shall be treated as penal charges and shall not be levied as penal interest. "
            "There shall be no capitalisation of penal charges and no further interest computed on penal charges. "
            "For unauthorised electronic transactions, zero liability applies if notified within 3 working days.\n\n"
            "2 KEY FACTS STATEMENT\n"
            "All regulated entities shall provide a Key Facts Statement (KFS) showing the Annual Percentage Rate (APR) "
            "with a validity period of at least 3 working days.\n",
            encoding="utf-8",
        )

        # 2. Non-binding literacy brochure (with softer wording + timeline mismatch + older effective date)
        brochure_path = tmp_path / "fame_brochure.txt"
        brochure_path.write_text(
            "1 CUSTOMER AWARENESS\n"
            "Banks may avoid charging excessive penal interest on delayed loan payments. Borrowers are advised to review terms.\n\n"
            "2 UNAUTHORISED TRANSACTIONS\n"
            "Always report any unauthorised electronic transaction immediately within 7 days to reduce potential loss.\n",
            encoding="utf-8",
        )

        # 3. Older circular (to test SUPERSEDES / AMENDS / CLARIFIES)
        old_circ_path = tmp_path / "old_penal_2022.txt"
        old_circ_path.write_text(
            "1 OLD GUIDELINES\n"
            "Earlier guidelines permitted penal interest provisions subject to board policy.\n",
            encoding="utf-8",
        )

        with circ_path.open("rb") as f:
            r1 = client.post(
                "/documents/upload",
                files={"file": (circ_path.name, f, "text/plain")},
                data={
                    "title": "RBI Circular — Penal Charges and KFS",
                    "issuer": "Reserve Bank of India",
                    "document_type": "CIRCULAR",
                    "source_type": "circular",
                    "source_url": "https://www.rbi.org.in/Scripts/NotificationUser.aspx?Id=12527",
                    "effective_date": "2024-04-01",
                    "status": "CURRENT",
                    "version": "RBI/2023-24/53",
                },
            )
        assert r1.status_code == 200, r1.text
        d1 = r1.json()
        assert d1["source_type"] == "circular"
        assert d1["binding_status"] == "binding"
        circ_id = d1["document_id"]

        with brochure_path.open("rb") as f:
            r2 = client.post(
                "/documents/upload",
                files={"file": (brochure_path.name, f, "text/plain")},
                data={
                    "title": "RBI FAME Financial Literacy Brochure",
                    "issuer": "Reserve Bank of India",
                    "document_type": "BROCHURE",
                    "source_type": "brochure",
                    "source_url": "https://www.rbi.org.in/commonman/English/Scripts/fame.aspx",
                    "effective_date": "2022-03-07",
                    "status": "CURRENT",
                },
            )
        assert r2.status_code == 200, r2.text
        d2 = r2.json()
        assert d2["source_type"] == "brochure"
        assert d2["binding_status"] == "non_binding_guidance"
        brochure_id = d2["document_id"]

        with old_circ_path.open("rb") as f:
            r3 = client.post(
                "/documents/upload",
                files={"file": (old_circ_path.name, f, "text/plain")},
                data={
                    "title": "Earlier Lending Guideline 2022",
                    "issuer": "Reserve Bank of India",
                    "document_type": "CIRCULAR",
                    "source_type": "circular",
                    "effective_date": "2022-01-01",
                    "status": "CURRENT",
                },
            )
        assert r3.status_code == 200, r3.text
        old_id = r3.json()["document_id"]

        # Verify document list returns counts & metadata
        docs_resp = client.get("/documents")
        assert docs_resp.status_code == 200
        docs = docs_resp.json()["documents"]
        assert len(docs) == 3
        assert all("chunk_count" in d and "section_count" in d for d in docs)

        # Verify relationships (SUPERSEDES + CLARIFIES + effective_from)
        rel_sup = client.post(
            "/relationships",
            json={
                "source_document_id": circ_id,
                "target_document_id": old_id,
                "relationship_type": "SUPERSEDES",
                "effective_from": "2024-04-01",
                "evidence": ["In supersession of earlier penal interest guidelines."],
            },
        )
        assert rel_sup.status_code == 200, rel_sup.text
        assert rel_sup.json()["effective_from"].startswith("2024-04-01")

        rel_clar = client.post(
            "/relationships",
            json={
                "source_document_id": brochure_id,
                "target_document_id": circ_id,
                "relationship_type": "CLARIFIES",
                "effective_from": "2022-03-07",
            },
        )
        assert rel_clar.status_code == 200, rel_clar.text

        all_rels = client.get("/relationships").json()
        assert all_rels["total"] == 2
        assert {r["relationship_type"] for r in all_rels["relationships"]} == {"SUPERSEDES", "CLARIFIES"}

        # Verify old doc status cascaded to SUPERSEDED
        old_doc = client.get(f"/documents/{old_id}").json()
        assert old_doc["status"] == "SUPERSEDED"

        # Citation-locked Ask (supported question)
        ask_ok = client.post(
            "/ask",
            json={"question": "Can banks capitalise penal charges?"},
        )
        assert ask_ok.status_code == 200
        ans = ask_ok.json()
        assert not ans["abstained"]
        assert len(ans["citations"]) >= 1
        # The compact answer leads with the finding. Verify the rule and
        # authority of its linked source instead of a fixed introductory line.
        assert "no capitalisation of penal charges" in ans["answer"].lower()
        assert ans["citations"][0]["binding_status"] == "binding"
        assert "no capitalisation of penal charges" in ans["citations"][0]["exact_snippet"].lower()
        assert "[E1]" in ans["answer"]
        assert "[E1] (" not in ans["answer"]
        c0 = ans["citations"][0]
        assert c0["doc_title"]
        assert c0["exact_snippet"]
        assert c0["page"] >= 1
        assert c0["binding_status"] in ("binding", "non_binding_guidance")

        # Document-scoped Ask
        ask_doc = client.post(
            "/ask",
            json={"question": "What is the KFS validity period?", "document_id": circ_id},
        )
        assert ask_doc.status_code == 200
        assert not ask_doc.json()["abstained"]
        assert all(c["document_id"] == circ_id for c in ask_doc.json()["citations"])

        # Low-confidence abstention
        ask_abstain = client.post(
            "/ask",
            json={"question": "What is the Federal Reserve SOFR overnight reverse repo rate?"},
        )
        assert ask_abstain.status_code == 200
        ab = ask_abstain.json()
        assert ab["abstained"] is True
        assert ab["status"] == "INSUFFICIENT_EVIDENCE"

        # Guidance vs. binding-rule drift check
        drift = client.get("/detection/drift").json()
        assert drift["summary"]["binding_documents"] >= 2
        assert drift["summary"]["guidance_documents"] >= 1
        assert drift["summary"]["total_findings"] >= 1
        types = {f["finding_type"] for f in drift["findings"]}
        assert types & {"CONFLICT", "GAP", "STALE_GUIDANCE"}

        # Golden RBI Evaluation seed + run both systems
        seed = client.post("/evaluation/cases/seed").json()
        assert seed["total"] >= 8

        ev_run = client.post("/evaluation/run", json={"system": "both"}).json()
        assert "regulens" in ev_run and "naive_rag" in ev_run
        assert "groundedness" in ev_run["regulens"]["metrics"]
        assert "recall_at_k" in ev_run["regulens"]["metrics"]
        assert "latency_ms" in ev_run["regulens"]["metrics"]

        # Audit exports (JSON & Markdown)
        md_exp = client.get("/detection/export?format=markdown")
        assert md_exp.status_code == 200
        assert "ReguLens Regulatory Audit Report" in md_exp.text
        assert "Evaluation Summary" in md_exp.text

        json_exp = client.get("/detection/export?format=json")
        assert json_exp.status_code == 200
        payload = json_exp.json()
        assert "drift_detection" in payload and "evaluation" in payload

    def test_ocr_poster_image_extraction(self, tmp_path):
        from PIL import Image, ImageDraw
        from app.ingestion.pdf_extractor import _configure_tesseract, extract_image_file

        if not _configure_tesseract():
            pytest.skip("Tesseract not installed")

        img = Image.new("RGB", (900, 220), "white")
        draw = ImageDraw.Draw(img)
        draw.text((30, 50), "RBI KEHTA HAI", fill="black")
        draw.text((30, 100), "Never share OTP PIN or CVV with anyone", fill="black")
        draw.text((30, 150), "Report cyber fraud at 1930", fill="black")
        poster_path = tmp_path / "rbi_poster.png"
        img.save(poster_path)

        extracted = extract_image_file(str(poster_path))
        assert extracted.extraction_method == "ocr"
        assert "OTP" in extracted.full_text.upper() or "1930" in extracted.full_text


def test_comparison_excerpt_preserves_ocr_fragments_and_marks_unreadable_text():
    from app.detection.supersession_engine import _clean_comparison_excerpt

    excerpt = _clean_comparison_excerpt("Video KYC (wh ovided) is available�.")

    assert "wh ovided" in excerpt
    assert "[unreadable]" in excerpt


def test_document_comparison_returns_extraction_method(monkeypatch):
    from app.database import Collections
    from app.detection import supersession_engine

    class Cursor(list):
        def sort(self, *_args):
            return self

        def limit(self, count):
            return self[:count]

    class Collection:
        def __init__(self, records):
            self.records = records

        def find_one(self, query, _projection=None):
            return next((record for record in self.records if record["document_id"] == query["document_id"]), None)

        def find(self, query, _projection=None):
            return Cursor(record for record in self.records if record["document_id"] == query["document_id"])

    docs = Collection([
        {"document_id": "new", "title": "New", "status": "CURRENT", "metadata": {"extraction_method": "ocr"}},
        {"document_id": "old", "title": "Old", "status": "AMENDED", "metadata": {"extraction_method": "pymupdf"}},
    ])

    class Database:
        def __getitem__(self, collection):
            if collection == Collections.DOCUMENTS:
                return docs
            return Collection([])

    monkeypatch.setattr(supersession_engine, "get_sync_db", Database)
    result = supersession_engine.compare_documents("new", "old")

    assert result["source_document"]["extraction_method"] == "ocr"
    assert result["target_document"]["extraction_method"] == "pymupdf"
