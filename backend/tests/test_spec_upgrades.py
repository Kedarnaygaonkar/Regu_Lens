"""Unit & integration tests for Multi-Document Chunking at Scale specification:
- Hierarchical sections, parent headings, cross-references (para 4.2, Annexure II, RBI/...)
- Structured table chunks (headers + row_records), footnotes, definitions, exact per-chunk pages
- SimHash near-duplicate detection with canonical_chunk_id & provenance_refs (no deletion)
- Multi-hop supersession chain resolution (AMENDS / SUPERSEDES / CONSOLIDATES / REFERENCES)
- Auto-detection of cross-document links
"""
from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "backend"))

os.environ["STORAGE_BACKEND"] = "mongomock"
os.environ["MONGODB_DATABASE"] = "ReguLens_SpecTest"
os.environ["EMBEDDING_PROVIDER"] = "local"
os.environ["EMBEDDING_DIMENSIONS"] = "128"
os.environ["LLM_PROVIDER"] = "local_extractive"


def _reset_db():
    from app.config import get_settings
    from app.database import reset_clients, setup_indexes
    get_settings.cache_clear()
    reset_clients()
    setup_indexes()


class TestStructureAwareSpecChunking:
    def test_cross_references_and_definitions(self):
        from app.utils.text_utils import detect_cross_references, is_definition_clause

        text = (
            'As referred to in para 4.2 and Annexure II of circular RBI/2023-24/53, '
            '"Penal Charges" means charges levied for non-compliance with material terms.'
        )
        refs = detect_cross_references(text)
        assert any("para 4.2" in r.lower() for r in refs)
        assert any("annexure ii" in r.lower() for r in refs)
        assert any("rbi/2023-24/53" in r.lower() for r in refs)
        assert is_definition_clause(text, "1. Definitions") is True

    def test_chunk_types_structured_table_and_exact_pages(self):
        from app.ingestion.chunker import structure_aware_chunk
        from app.ingestion.structure_detector import DetectedSection
        from app.models.chunk import ChunkType

        section = DetectedSection(
            section_number="2.1",
            section_title="Definitions and Liability",
            section_path="2 > 2.1",
            parent_section_number="2",
            parent_heading_title="Customer Protection",
            page_start=5,
            page_end=6,
            text=(
                '[PAGE 5]\n"Zero Liability" means the customer pays nothing for unauthorised breach.\n\n'
                '[PAGE 6]\nSee para 4.2 and Annexure I for detailed reporting procedures.'
            ),
            tables=[
                {
                    "page": 5,
                    "rows": [
                        ["Reporting Window", "Liability"],
                        ["Within 3 working days", "Zero liability"],
                        ["4 to 7 working days", "Capped liability"],
                    ],
                }
            ],
            footnotes=["* Applies to third-party breach scenarios."],
            references=["para 4.2", "Annexure I"],
            level=2,
        )

        chunks = structure_aware_chunk([section], "doc_1", {"2.1": "sec_1"}, max_chunk_chars=2000)
        types = {c.chunk_type for c in chunks}
        assert ChunkType.TABLE in types
        assert ChunkType.DEFINITION in types
        assert ChunkType.PROSE in types
        assert ChunkType.FOOTNOTE in types

        table_chunk = next(c for c in chunks if c.chunk_type == ChunkType.TABLE)
        assert table_chunk.metadata["structured_table"]["headers"] == ["Reporting Window", "Liability"]
        assert len(table_chunk.metadata["structured_table"]["row_records"]) == 2
        assert table_chunk.page_number == 5

        prose_chunk = next(c for c in chunks if c.chunk_type == ChunkType.PROSE)
        assert prose_chunk.page_number == 6
        assert "[PAGE" not in prose_chunk.chunk_text


class TestSimHashNearDuplicateProvenance:
    def test_near_duplicates_linked_not_deleted(self):
        _reset_db()
        from app.database import Collections, get_sync_db
        from app.detection.duplicate_detector import compute_simhash, detect_near_duplicates, hamming_distance
        from app.utils.hashing import sha256_hash

        t1 = (
            "All regulated entities shall maintain a board-approved policy on penal charges "
            "ensuring no capitalisation of penal charges and fair treatment of retail borrowers."
        )
        t2 = (
            "All regulated entities shall maintain a board-approved policy on penal charges "
            "ensuring no capitalisation of penal charges and fair treatment for retail borrowers."
        )
        assert hamming_distance(compute_simhash(t1), compute_simhash(t2)) <= 8

        db = get_sync_db()
        for cid, did, txt in [("c1", "d1", t1), ("c2", "d2", t2)]:
            db[Collections.CHUNKS].insert_one({
                "chunk_id": cid,
                "document_id": did,
                "section_number": "3.1",
                "page_number": 4,
                "page_start": 4,
                "text": txt,
                "chunk_text": txt,
                "content_hash": sha256_hash(txt),
                "hash": sha256_hash(txt),
                "canonical_chunk_id": cid,
                "provenance_refs": [],
                "source_type": "circular",
                "metadata": {"chunking_strategy": "structure_aware", "doc_title": f"Doc {did}"},
            })

        groups = detect_near_duplicates("d1", threshold=0.88, compare_against_all=True)
        assert len(groups) == 1
        # Verify NEVER deleted — both chunks still exist and link to canonical_chunk_id
        assert db[Collections.CHUNKS].count_documents({}) == 2
        c2 = db[Collections.CHUNKS].find_one({"chunk_id": "c2"})
        assert c2["canonical_chunk_id"] == "c1"
        assert c2["provenance_refs"][0]["document_id"] == "d1"


class TestSupersessionChainResolver:
    def test_multi_hop_operative_rule_resolution(self):
        _reset_db()
        from app.database import Collections, get_sync_db
        from app.detection.supersession_engine import (
            auto_detect_and_link_relationships,
            create_relationship,
            resolve_operative_rule,
        )
        from app.models.relationship import RelationshipType

        db = get_sync_db()
        for did, title, ver, refs in [
            ("d2019", "Circular 2019", "RBI/2019-20/001", []),
            ("d2022", "Amendment 2022", "RBI/2022-23/045", ["RBI/2019-20/001"]),
            ("d2025", "Master Direction 2025", "RBI/2025-26/170", ["RBI/2022-23/045"]),
        ]:
            db[Collections.DOCUMENTS].insert_one({
                "document_id": did,
                "id": did,
                "title": title,
                "doc_title": title,
                "version": ver,
                "status": "CURRENT",
                "effective_date": datetime(2025, 1, 1) if did == "d2025" else datetime(2022, 1, 1),
                "metadata": {"detected_references": refs},
            })
            db[Collections.CHUNKS].insert_one({
                "chunk_id": f"c_{did}",
                "document_id": did,
                "text": f"In supersession of earlier circular {refs[0] if refs else ''}.",
                "metadata": {"chunking_strategy": "structure_aware"},
            })

        create_relationship("d2022", "d2019", RelationshipType.SUPERSEDES, effective_from=datetime(2022, 7, 1))
        create_relationship("d2025", "d2022", RelationshipType.CONSOLIDATES, effective_from=datetime(2025, 11, 28))

        resolved = resolve_operative_rule("d2019")
        assert resolved["is_superseded"] is True
        assert resolved["operative_document_id"] == "d2025"
        assert len(resolved["chain"]) == 3

        # Auto-detect should also work idempotently
        auto = auto_detect_and_link_relationships()
        assert auto["documents_scanned"] == 3
