"""
Version and Supersession Engine for ReguLens.

Tracks how regulatory documents relate to each other over time:
  AMENDS, SUPERSEDES, PARTIALLY_AMENDS, CONSOLIDATES, REPLACES, CLARIFIES, REFERENCES
with explicit `effective_from` dates, confidence scores, and textual evidence.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.database import Collections, get_sync_db
from app.models.document import DocumentStatus
from app.models.relationship import DocumentRelationship, RelationshipType
from app.utils.text_utils import detect_circular_references, detect_supersession_language

logger = logging.getLogger(__name__)


def _clean_comparison_excerpt(txt: str, limit: int = 320) -> str:
    """Remove layout noise without dropping short OCR fragments that may be word parts."""
    cleaned = (txt or "").replace("\ufffd", " [unreadable] ")
    cleaned = re.sub(r"\[PAGE\s+\d+\]", " ", cleaned)
    cleaned = re.sub(r"[~_|\\^`°•■◆●▪;=*<>]+", " ", cleaned)
    cleaned = re.sub(r"\b\d{1,2}(?=[a-z]{3,})", "", cleaned)

    words = []
    for word in cleaned.split():
        token = word.strip(".,!?()[]{}\"'’‘:-")
        if not token:
            continue
        if len(token) <= 4 and re.search(r"[a-z][A-Z]", token) and token.upper() not in {
            "KYC", "RBI", "OVD", "ATM", "OTP", "PAN", "PIN", "UID",
        }:
            continue
        words.append(word)

    cleaned = re.sub(r"\s+", " ", " ".join(words)).strip(" ,;:-")
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])", cleaned)
        if len(sentence.strip()) >= 25
    ]
    readable_sentences = [
        sentence
        for sentence in sentences
        if sentence[0].isupper() and sum(char.isalpha() for char in sentence) / max(len(sentence), 1) > 0.65
    ]
    excerpt = " ".join(readable_sentences) if readable_sentences else cleaned
    if len(excerpt) <= limit:
        return excerpt
    return excerpt[:limit].rsplit(" ", 1)[0] + "…"


RELATIONSHIP_PATTERNS = {
    RelationshipType.SUPERSEDES: [
        re.compile(r"supersed(?:es|ed|ing)\s+(?:the\s+)?(?:provisions?\s+of\s+)?", re.IGNORECASE),
        re.compile(r"in\s+supersession\s+of", re.IGNORECASE),
        re.compile(r"stand(?:s)?\s+(?:cancelled|rescinded|withdrawn)", re.IGNORECASE),
    ],
    RelationshipType.PARTIALLY_AMENDS: [
        re.compile(r"in\s+partial\s+modification\s+of", re.IGNORECASE),
        re.compile(r"partial(?:ly)?\s+amend", re.IGNORECASE),
        re.compile(r"partial(?:ly)?\s+supersed", re.IGNORECASE),
    ],
    RelationshipType.AMENDS: [
        re.compile(r"amend(?:s|ed|ment)\s+to", re.IGNORECASE),
        re.compile(r"modif(?:ies|ied|ication)\s+(?:the\s+)?", re.IGNORECASE),
        re.compile(r"substitut(?:es|ed|ing)\s+(?:the\s+)?", re.IGNORECASE),
    ],
    RelationshipType.CONSOLIDATES: [
        re.compile(r"consolidat(?:es|ed|ing)\s+(?:the\s+)?", re.IGNORECASE),
        re.compile(r"master\s+direction", re.IGNORECASE),
    ],
    RelationshipType.CLARIFIES: [
        re.compile(r"clarif(?:ies|ication)\s+(?:the\s+)?", re.IGNORECASE),
        re.compile(r"FAQ|frequently\s+asked", re.IGNORECASE),
    ],
    RelationshipType.REPLACES: [
        re.compile(r"replac(?:es|ed|ing)\s+(?:the\s+)?", re.IGNORECASE),
    ],
}


def detect_relationships_from_text(
    source_document_id: str,
    source_text: str,
    source_title: str = "",
) -> List[Dict[str, Any]]:
    """Analyze text to detect candidate relationship evidence snippets."""
    relationships = []
    supersession_snippets = detect_supersession_language(source_text)
    circular_refs = detect_circular_references(source_text)

    for snippet in supersession_snippets:
        rel_type = _classify_snippet(snippet)
        if rel_type is None:
            continue
        relationships.append({
            "source_document_id": source_document_id,
            "relationship_type": rel_type,
            "evidence": [snippet],
            "circular_refs": circular_refs,
            "confidence": _estimate_confidence(snippet, rel_type),
        })
    return relationships


def _classify_snippet(snippet: str) -> Optional[RelationshipType]:
    for rel_type, patterns in RELATIONSHIP_PATTERNS.items():
        for pattern in patterns:
            if pattern.search(snippet):
                return rel_type
    return RelationshipType.AMENDS


def _estimate_confidence(snippet: str, rel_type: RelationshipType) -> float:
    high_confidence = ["in supersession of", "supersedes", "stand cancelled", "replaces"]
    for phrase in high_confidence:
        if phrase.lower() in snippet.lower():
            return 0.95
    return 0.75


def create_relationship(
    source_document_id: str,
    target_document_id: str,
    relationship_type: RelationshipType,
    confidence: float = 1.0,
    evidence: Optional[List[str]] = None,
    affected_sections: Optional[List[str]] = None,
    effective_date: Optional[datetime] = None,
    effective_from: Optional[datetime] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> DocumentRelationship:
    """Create and persist a document relationship with `effective_from` support."""
    db = get_sync_db()
    rels_col = db[Collections.DOCUMENT_RELATIONSHIPS]
    docs_col = db[Collections.DOCUMENTS]

    eff = effective_from or effective_date

    existing = rels_col.find_one({
        "source_document_id": source_document_id,
        "target_document_id": target_document_id,
        "relationship_type": relationship_type.value,
    })
    if existing:
        # Update effective_from/evidence if newly provided
        updates: Dict[str, Any] = {}
        if eff and not existing.get("effective_from"):
            updates["effective_from"] = eff
            updates["effective_date"] = eff
        if evidence:
            merged_ev = list(dict.fromkeys((existing.get("evidence") or []) + evidence))
            updates["evidence"] = merged_ev
        if updates:
            rels_col.update_one({"relationship_id": existing["relationship_id"]}, {"$set": updates})
            existing.update(updates)
        return DocumentRelationship(**{k: v for k, v in existing.items() if k != "_id"})

    relationship_id = str(uuid.uuid4())
    rel = DocumentRelationship(
        relationship_id=relationship_id,
        source_document_id=source_document_id,
        target_document_id=target_document_id,
        relationship_type=relationship_type,
        confidence=confidence,
        evidence=evidence or [],
        affected_sections=affected_sections,
        effective_date=eff,
        effective_from=eff,
        metadata=metadata or {},
    )

    rels_col.insert_one(rel.model_dump())
    logger.info(
        f"Relationship created: {source_document_id} --[{relationship_type.value}]--> "
        f"{target_document_id} (effective_from={eff}, confidence={confidence})"
    )

    _update_document_statuses(source_document_id, target_document_id, relationship_type, docs_col)
    return rel


def delete_relationship(relationship_id: str) -> bool:
    db = get_sync_db()
    res = db[Collections.DOCUMENT_RELATIONSHIPS].delete_one({"relationship_id": relationship_id})
    return res.deleted_count > 0


def _update_document_statuses(
    source_id: str,
    target_id: str,
    rel_type: RelationshipType,
    docs_col,
) -> None:
    target_status = {
        RelationshipType.SUPERSEDES: DocumentStatus.SUPERSEDED,
        RelationshipType.PARTIALLY_AMENDS: DocumentStatus.PARTIALLY_SUPERSEDED,
        RelationshipType.AMENDS: DocumentStatus.AMENDED,
        RelationshipType.CONSOLIDATES: DocumentStatus.SUPERSEDED,
        RelationshipType.REPLACES: DocumentStatus.SUPERSEDED,
        RelationshipType.CLARIFIES: None,
        RelationshipType.REFERENCES: None,
    }.get(rel_type)

    if target_status is not None:
        docs_col.update_one(
            {"document_id": target_id},
            {"$set": {"status": target_status.value, "updated_at": datetime.utcnow()}},
        )
        _update_chunk_statuses(target_id, target_status)

    if rel_type in (RelationshipType.SUPERSEDES, RelationshipType.CONSOLIDATES, RelationshipType.REPLACES):
        docs_col.update_one(
            {"document_id": source_id},
            {"$set": {"supersedes_document_id": target_id, "updated_at": datetime.utcnow()}},
        )


def _update_chunk_statuses(document_id: str, status: Optional[DocumentStatus]) -> None:
    if status is None:
        return
    db = get_sync_db()
    db[Collections.CHUNKS].update_many(
        {"document_id": document_id},
        {"$set": {"document_status": status.value}},
    )


def _get_doc_brief(docs_col, doc_id: str) -> Dict[str, Any]:
    doc = docs_col.find_one({"document_id": doc_id}, {"_id": 0})
    if not doc:
        return {"document_id": doc_id, "title": doc_id, "status": "UNKNOWN"}
    return {
        "document_id": doc_id,
        "title": doc.get("doc_title") or doc.get("title", ""),
        "status": doc.get("status", "UNKNOWN"),
        "source_type": doc.get("source_type"),
        "binding_status": doc.get("binding_status"),
        "publication_date": doc.get("publication_date"),
        "effective_date": doc.get("effective_date"),
        "issuer": doc.get("issuer", ""),
        "version": doc.get("version"),
    }


def get_document_lineage(document_id: str) -> Dict[str, Any]:
    """Get full lineage (outgoing & incoming relationships) for a document."""
    db = get_sync_db()
    rels_col = db[Collections.DOCUMENT_RELATIONSHIPS]
    docs_col = db[Collections.DOCUMENTS]

    outgoing = list(rels_col.find({"source_document_id": document_id}))
    incoming = list(rels_col.find({"target_document_id": document_id}))

    return {
        "document_id": document_id,
        "document_info": _get_doc_brief(docs_col, document_id),
        "supersedes": [
            {
                **{k: v for k, v in r.items() if k != "_id"},
                "effective_from": r.get("effective_from") or r.get("effective_date"),
                "target_info": _get_doc_brief(docs_col, r["target_document_id"]),
            }
            for r in outgoing
        ],
        "superseded_by": [
            {
                **{k: v for k, v in r.items() if k != "_id"},
                "effective_from": r.get("effective_from") or r.get("effective_date"),
                "source_info": _get_doc_brief(docs_col, r["source_document_id"]),
            }
            for r in incoming
        ],
    }


def get_all_relationships(relationship_type: Optional[str] = None) -> Dict[str, Any]:
    """Return global relationship graph (nodes + enriched edges)."""
    db = get_sync_db()
    rels_col = db[Collections.DOCUMENT_RELATIONSHIPS]
    docs_col = db[Collections.DOCUMENTS]

    query: Dict[str, Any] = {}
    if relationship_type:
        query["relationship_type"] = relationship_type.upper()

    raw_rels = list(rels_col.find(query, {"_id": 0}).sort("effective_from", -1))
    doc_ids = set()
    for r in raw_rels:
        doc_ids.add(r.get("source_document_id", ""))
        doc_ids.add(r.get("target_document_id", ""))

    doc_map = {did: _get_doc_brief(docs_col, did) for did in doc_ids if did}
    enriched = [
        {
            **r,
            "effective_from": r.get("effective_from") or r.get("effective_date"),
            "source_info": doc_map.get(r.get("source_document_id", "")),
            "target_info": doc_map.get(r.get("target_document_id", "")),
        }
        for r in raw_rels
    ]

    all_docs = [
        {
            "document_id": d["document_id"],
            "title": d.get("doc_title") or d.get("title", ""),
            "status": d.get("status", "UNKNOWN"),
            "source_type": d.get("source_type"),
            "binding_status": d.get("binding_status"),
            "effective_date": d.get("effective_date"),
        }
        for d in docs_col.find({}, {"_id": 0})
    ]

    return {
        "relationships": enriched,
        "total": len(enriched),
        "nodes": all_docs,
    }


def resolve_current_status(document_id: str) -> str:
    db = get_sync_db()
    doc = db[Collections.DOCUMENTS].find_one({"document_id": document_id}, {"status": 1})
    if not doc:
        return DocumentStatus.UNKNOWN.value

    superseding = db[Collections.DOCUMENT_RELATIONSHIPS].find_one({
        "target_document_id": document_id,
        "relationship_type": {"$in": [
            RelationshipType.SUPERSEDES.value,
            RelationshipType.CONSOLIDATES.value,
            RelationshipType.REPLACES.value,
        ]},
    })
    if superseding:
        return DocumentStatus.SUPERSEDED.value

    partially = db[Collections.DOCUMENT_RELATIONSHIPS].find_one({
        "target_document_id": document_id,
        "relationship_type": RelationshipType.PARTIALLY_AMENDS.value,
    })
    if partially:
        return DocumentStatus.PARTIALLY_SUPERSEDED.value

    amended = db[Collections.DOCUMENT_RELATIONSHIPS].find_one({
        "target_document_id": document_id,
        "relationship_type": RelationshipType.AMENDS.value,
    })
    if amended:
        return DocumentStatus.AMENDED.value

    return doc.get("status", DocumentStatus.UNKNOWN.value)


def resolve_operative_rule(document_id: str) -> Dict[str, Any]:
    """
    Traverse SUPERSEDES / CONSOLIDATES / REPLACES / AMENDS chains forward
    (from older target_document_id -> newer source_document_id) to determine
    which document is currently operative, returning the full chain history.
    """
    db = get_sync_db()
    rels_col = db[Collections.DOCUMENT_RELATIONSHIPS]
    docs_col = db[Collections.DOCUMENTS]

    chain: List[Dict[str, Any]] = []
    visited = set()
    current_id = document_id

    while current_id and current_id not in visited:
        visited.add(current_id)
        doc_info = _get_doc_brief(docs_col, current_id)
        incoming = list(
            rels_col.find(
                {
                    "target_document_id": current_id,
                    "relationship_type": {"$in": [
                        RelationshipType.SUPERSEDES.value,
                        RelationshipType.CONSOLIDATES.value,
                        RelationshipType.REPLACES.value,
                        RelationshipType.AMENDS.value,
                    ]},
                },
                {"_id": 0},
            )
        )
        chain.append(doc_info)
        if not incoming:
            break

        # Prefer full supersession/consolidation over partial/amends, then latest effective date
        priority = {
            RelationshipType.SUPERSEDES.value: 3,
            RelationshipType.CONSOLIDATES.value: 3,
            RelationshipType.REPLACES.value: 3,
            RelationshipType.AMENDS.value: 1,
        }
        incoming.sort(
            key=lambda r: (
                priority.get(r.get("relationship_type", ""), 0),
                str(r.get("effective_from") or r.get("effective_date") or ""),
            ),
            reverse=True,
        )
        next_rel = incoming[0]
        next_id = next_rel.get("source_document_id")
        if next_id in visited:
            break
        if next_rel.get("relationship_type") in (
            RelationshipType.SUPERSEDES.value,
            RelationshipType.CONSOLIDATES.value,
            RelationshipType.REPLACES.value,
        ):
            current_id = next_id
        else:
            # Track amendment but do not mark old rule completely replaced
            chain.append({**_get_doc_brief(docs_col, next_id), "relation": "AMENDS"})
            break

    operative = _get_doc_brief(docs_col, current_id)
    return {
        "queried_document_id": document_id,
        "operative_document_id": current_id,
        "operative_document": operative,
        "is_superseded": current_id != document_id,
        "chain": chain,
    }


def auto_detect_and_link_relationships() -> Dict[str, Any]:
    """
    Scan all ingested documents for circular/Master Direction references matching
    other ingested documents' `version` identifiers and create REFERENCES /
    SUPERSEDES / CONSOLIDATES / AMENDS links automatically.
    """
    db = get_sync_db()
    docs = list(db[Collections.DOCUMENTS].find({}, {"_id": 0}))
    chunks_col = db[Collections.CHUNKS]

    # Map normalized version strings -> doc
    version_map: Dict[str, Dict[str, Any]] = {}
    for d in docs:
        ver = (d.get("version") or "").strip().lower().replace(" ", "")
        if len(ver) >= 6:
            version_map[ver] = d

    created = []
    for d in docs:
        did = d["document_id"]
        detected_refs = [
            str(r).strip().lower().replace(" ", "")
            for r in (d.get("metadata", {}).get("detected_references") or [])
        ]
        if not detected_refs:
            continue

        sample_text = " ".join(
            (c.get("text") or "")[:500]
            for c in chunks_col.find({"document_id": did, "metadata.chunking_strategy": "structure_aware"}, {"text": 1}).limit(8)
        )

        for ref_norm in set(detected_refs):
            target = version_map.get(ref_norm)
            if not target or target["document_id"] == did:
                continue
            # Classify relation from wording around reference
            idx = sample_text.lower().find(ref_norm[:8])
            window = sample_text[max(0, idx - 120): idx + 180] if idx >= 0 else ""
            if re.search(r"in supersession of|supersed", window, re.IGNORECASE):
                rel_type = RelationshipType.SUPERSEDES
                conf = 0.85
            elif re.search(r"consolidat", window, re.IGNORECASE):
                rel_type = RelationshipType.CONSOLIDATES
                conf = 0.80
            elif re.search(r"amend|modif", window, re.IGNORECASE):
                rel_type = RelationshipType.AMENDS
                conf = 0.78
            else:
                rel_type = RelationshipType.REFERENCES
                conf = 0.70

            rel = create_relationship(
                source_document_id=did,
                target_document_id=target["document_id"],
                relationship_type=rel_type,
                confidence=conf,
                evidence=[window.strip() or f"Detected reference to {target.get('version')}"],
                effective_from=d.get("effective_date") or d.get("publication_date"),
            )
            created.append(rel.model_dump())

    return {"documents_scanned": len(docs), "links_processed": len(created), "links": created}


def compare_documents(source_id: str, target_id: str) -> Dict[str, Any]:
    """
    Build a side-by-side comparison between a newer source document and an older target document:
    metadata diff, added/removed section headings, and matched clause pairs with numeric/rule changes.
    """
    db = get_sync_db()
    docs_col = db[Collections.DOCUMENTS]
    secs_col = db[Collections.SECTIONS]
    chunks_col = db[Collections.CHUNKS]

    src_doc = docs_col.find_one({"document_id": source_id}, {"_id": 0}) or {"document_id": source_id, "title": source_id}
    tgt_doc = docs_col.find_one({"document_id": target_id}, {"_id": 0}) or {"document_id": target_id, "title": target_id}

    src_secs = list(secs_col.find({"document_id": source_id}, {"_id": 0}).sort("page_start", 1))
    tgt_secs = list(secs_col.find({"document_id": target_id}, {"_id": 0}).sort("page_start", 1))

    src_chunks = list(chunks_col.find({"document_id": source_id, "metadata.chunking_strategy": "structure_aware"}, {"_id": 0, "embedding": 0}).limit(80))
    tgt_chunks = list(chunks_col.find({"document_id": target_id, "metadata.chunking_strategy": "structure_aware"}, {"_id": 0, "embedding": 0}).limit(80))

    def _norm_title(s: Dict[str, Any]) -> str:
        return re.sub(r"[^a-z0-9 ]+", " ", (s.get("section_title") or "").lower()).strip()

    src_by_title = {_norm_title(s): s for s in src_secs if _norm_title(s)}
    tgt_by_title = {_norm_title(s): s for s in tgt_secs if _norm_title(s)}

    num_re = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent|working\s+days?|days?|years?|months?|₹|rs\.?|lakh|crore)\b", re.IGNORECASE)
    stop = {"the", "and", "for", "with", "that", "this", "from", "shall", "will", "bank", "banks", "under", "section"}

    def _tokens(txt: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]{4,}", txt.lower()) if w not in stop}

    clause_diffs: List[Dict[str, Any]] = []
    seen_pairs = set()

    # 1. Match by identical/similar section titles first
    for title_key, s_sec in src_by_title.items():
        if title_key in tgt_by_title:
            t_sec = tgt_by_title[title_key]
            s_txt = (s_sec.get("text") or "").strip()
            t_txt = (t_sec.get("text") or "").strip()
            if s_txt[:200] == t_txt[:200]:
                continue
            s_nums = sorted({m.group(0).lower() for m in num_re.finditer(s_txt)})
            t_nums = sorted({m.group(0).lower() for m in num_re.finditer(t_txt)})
            clause_diffs.append({
                "topic": s_sec.get("section_title") or f"Section {s_sec.get('section_number')}",
                "match_type": "SECTION_HEADING",
                "old_page": t_sec.get("page_start"),
                "new_page": s_sec.get("page_start"),
                "old_excerpt": _clean_comparison_excerpt(t_txt),
                "new_excerpt": _clean_comparison_excerpt(s_txt),
                "old_figures": t_nums[:6],
                "new_figures": s_nums[:6],
            })
            seen_pairs.add((s_sec.get("section_id"), t_sec.get("section_id")))

    # 2. Match top overlapping chunks when section titles differ (e.g. leaflet vs MD)
    if len(clause_diffs) < 4:
        candidates = []
        for sc in src_chunks[:30]:
            st = _tokens(sc.get("text") or "")
            if len(st) < 5:
                continue
            for tc in tgt_chunks[:30]:
                tt = _tokens(tc.get("text") or "")
                if len(tt) < 5:
                    continue
                jaccard = len(st & tt) / max(len(st | tt), 1)
                if jaccard >= 0.14:
                    candidates.append((jaccard, sc, tc))
        candidates.sort(key=lambda x: x[0], reverse=True)
        used_s, used_t = set(), set()
        for jaccard, sc, tc in candidates:
            if sc["chunk_id"] in used_s or tc["chunk_id"] in used_t:
                continue
            if (sc.get("text") or "")[:180] == (tc.get("text") or "")[:180]:
                continue
            used_s.add(sc["chunk_id"])
            used_t.add(tc["chunk_id"])
            s_txt = (sc.get("text") or "").strip()
            t_txt = (tc.get("text") or "").strip()
            clause_diffs.append({
                "topic": sc.get("section_title") or tc.get("section_title") or f"Shared Topic ({int(jaccard*100)}% overlap)",
                "match_type": "CONTENT_OVERLAP",
                "old_page": tc.get("page_number") or tc.get("page_start"),
                "new_page": sc.get("page_number") or sc.get("page_start"),
                "old_excerpt": _clean_comparison_excerpt(t_txt),
                "new_excerpt": _clean_comparison_excerpt(s_txt),
                "old_figures": sorted({m.group(0).lower() for m in num_re.finditer(t_txt)})[:6],
                "new_figures": sorted({m.group(0).lower() for m in num_re.finditer(s_txt)})[:6],
            })
            if len(clause_diffs) >= 6:
                break

    def _clean_heading(h: Optional[str]) -> str:
        t = re.sub(r"\.{3,}.*$", "", (h or "")).strip()
        return t[:90]

    added_headings = [
        {"section_number": s.get("section_number"), "section_title": _clean_heading(s.get("section_title")), "page": s.get("page_start")}
        for k, s in src_by_title.items() if k not in tgt_by_title and _clean_heading(s.get("section_title"))
    ][:6]
    removed_headings = [
        {"section_number": s.get("section_number"), "section_title": _clean_heading(s.get("section_title")), "page": s.get("page_start")}
        for k, s in tgt_by_title.items() if k not in src_by_title and _clean_heading(s.get("section_title"))
    ][:6]

    src_bind = src_doc.get("binding_status") or "unknown"
    tgt_bind = tgt_doc.get("binding_status") or "unknown"
    authority_labels = {
        "binding": "binding rules",
        "guidance": "non-binding guidance",
    }
    src_authority = authority_labels.get(src_bind.lower(), "authority not specified")
    tgt_authority = authority_labels.get(tgt_bind.lower(), "authority not specified")

    def _count_label(count: int, singular: str) -> str:
        return f"{count} {singular if count == 1 else singular + 's'}"

    summary_points = [
        f"Document authority: The newer document is classified as {src_authority}; the older document is classified as {tgt_authority}.",
        f"Document length: The newer document has {_count_label(len(src_secs), 'section')}; the older document has {_count_label(len(tgt_secs), 'section')}.",
        (
            f"Shared content: Found {_count_label(len(clause_diffs), 'topic')} with similar text in both documents."
            if clause_diffs
            else "Shared content: No similar text was found. The documents may cover different topics."
        ),
    ]

    return {
        "summary_points": summary_points,
        "source_document": {
            "document_id": source_id,
            "title": src_doc.get("doc_title") or src_doc.get("title", source_id),
            "status": src_doc.get("status", "UNKNOWN"),
            "binding_status": src_doc.get("binding_status"),
            "extraction_method": (src_doc.get("metadata") or {}).get("extraction_method"),
            "effective_date": src_doc.get("effective_date"),
            "section_count": len(src_secs),
            "chunk_count": len(src_chunks),
        },
        "target_document": {
            "document_id": target_id,
            "title": tgt_doc.get("doc_title") or tgt_doc.get("title", target_id),
            "status": tgt_doc.get("status", "UNKNOWN"),
            "binding_status": tgt_doc.get("binding_status"),
            "extraction_method": (tgt_doc.get("metadata") or {}).get("extraction_method"),
            "effective_date": tgt_doc.get("effective_date"),
            "section_count": len(tgt_secs),
            "chunk_count": len(tgt_chunks),
        },
        "clause_diffs": clause_diffs,
        "added_headings": added_headings,
        "removed_headings": removed_headings,
    }

