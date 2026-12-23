"""
Version and Supersession Engine for ReguLens.

Tracks how regulatory documents relate to each other over time:
  AMENDS, SUPERSEDES, PARTIALLY_AMENDS, CONSOLIDATES, REPLACES, CLARIFIES, REFERENCES
with explicit `effective_from` dates, confidence scores, and textual evidence.
"""
from __future__ import annotations

import json
from pathlib import Path
import logging
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional

from app.database import Collections, get_sync_db
from app.models.relationship import DocumentRelationship, RelationshipType
from app.utils.text_utils import detect_circular_references, detect_supersession_language

logger = logging.getLogger(__name__)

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

    if not source_document_id or source_document_id == target_document_id:
        raise ValueError("Choose two different documents")
    for did in (source_document_id, target_document_id):
        if not docs_col.find_one({"document_id": did}, {"_id": 1}):
            raise ValueError(f"Unknown document {did}")
    if relationship_type.value in REPLACEMENTS:
        # A replacement must never point back to itself through another replacement.
        pending, visited = [target_document_id], set()
        while pending:
            parent = pending.pop()
            if parent == source_document_id:
                raise ValueError("Replacement would create a cycle")
            if parent not in visited:
                visited.add(parent)
                pending.extend(row["target_document_id"] for row in rels_col.find(
                    {"source_document_id": parent, "relationship_type": {"$in": list(REPLACEMENTS)}},
                    {"target_document_id": 1}))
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
            version_snapshot()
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

    version_snapshot()
    return rel


def delete_relationship(relationship_id: str) -> bool:
    db = get_sync_db()
    res = db[Collections.DOCUMENT_RELATIONSHIPS].delete_one({"relationship_id": relationship_id})
    if res.deleted_count:
        version_snapshot()
    return bool(res.deleted_count)


REPLACEMENTS = {"SUPERSEDES", "REPLACES", "CONSOLIDATES"}
CHANGES = REPLACEMENTS | {"PARTIALLY_AMENDS", "AMENDS"}


def utc_day(value=None):
    if value is None:
        return datetime.now(timezone.utc).date()
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if isinstance(value, datetime):
        return (value.astimezone(timezone.utc) if value.tzinfo else value).date()
    return value


def version_snapshot(as_of=None, *, documents=None):
    """Derive metadata from original status and effective edges. Past views never mutate live state."""
    db = get_sync_db()
    coll = db[Collections.DOCUMENTS]
    docs = documents if documents is not None else {d["document_id"]: d for d in coll.find({}, {
        "_id": 0, "document_id": 1, "status": 1, "base_status": 1,
        "effective_date": 1, "publication_date": 1, "supersedes_document_id": 1, "index_pending": 1,
    })}
    day = utc_day(as_of)
    links = list(db[Collections.DOCUMENT_RELATIONSHIPS].find({}, {"_id": 0}))
    incoming, outgoing = {}, {}
    available = set()
    for did, doc in docs.items():
        if doc.get("index_pending"):
            continue
        start = doc.get("effective_date") or doc.get("publication_date")
        if (not start and as_of is None) or (start and utc_day(start) <= day):
            available.add(did)
    for link in links:
        src, dst = link["source_document_id"], link["target_document_id"]
        if src not in available or dst not in available:
            continue
        eff = link.get("effective_from") or link.get("effective_date") or docs[src].get("effective_date") or docs[src].get("publication_date")
        if (eff and utc_day(eff) > day) or (not eff and as_of is not None):
            continue
        if eff and not link.get("effective_from"):
            link["effective_from"] = eff
        incoming.setdefault(dst, []).append(link)
        if link["relationship_type"] in REPLACEMENTS:
            outgoing.setdefault(src, []).append(link)
    def order(r):
        return (r["relationship_type"] in REPLACEMENTS, str(r.get("effective_from") or r.get("effective_date") or ""), r["relationship_id"])
    for group in [*incoming.values(), *outgoing.values()]:
        group.sort(key=order, reverse=True)
    statuses = {}
    for did, d in docs.items():
        base = d.get("base_status", d.get("status", "UNKNOWN"))
        kinds = {r["relationship_type"] for r in incoming.get(did, [])}
        status = base
        if kinds & REPLACEMENTS:
            status = "SUPERSEDED"
        elif base not in ("HISTORICAL", "SUPERSEDED"):
            if "PARTIALLY_AMENDS" in kinds:
                status = "PARTIALLY_SUPERSEDED"
            elif "AMENDS" in kinds:
                status = "AMENDED"
        statuses[did] = status
        if as_of is not None:
            continue
        target = outgoing[did][0]["target_document_id"] if did in outgoing else None
        if "base_status" not in d or d.get("status") != status or d.get("supersedes_document_id") != target:
            coll.update_one({"document_id": did}, {"$set": {
                "base_status": base, "status": status, "supersedes_document_id": target,
                "updated_at": datetime.utcnow(),
            }})
            if d.get("status") != status:
                db[Collections.CHUNKS].update_many({"document_id": did}, {"$set": {"document_status": status}})
    return statuses, available, incoming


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
    version_snapshot()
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
    version_snapshot()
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


def resolve_current_status(document_id: str, as_of=None) -> str:
    statuses, available, _ = version_snapshot(as_of)
    return statuses.get(document_id, "UNKNOWN") if document_id in available else "UNKNOWN"


def resolve_operative_rule(document_id: str, as_of: Optional[date] = None) -> Dict[str, Any]:
    statuses, available, incoming = version_snapshot(as_of)
    docs = get_sync_db()[Collections.DOCUMENTS]
    def brief(did):
        return {**_get_doc_brief(docs, did), "status": statuses.get(did, "UNKNOWN")}
    chain, seen, scopes = [], set(), []
    current = document_id if document_id in available else None
    while current:
        if current in seen:
            current = None
            break
        seen.add(current)
        chain.append(brief(current))
        links = incoming.get(current, [])
        replacements = [r for r in links if r["relationship_type"] in REPLACEMENTS]
        if replacements:
            scope = replacements[0].get("metadata", {}).get("scope")
            if scope:
                scopes.append(scope)
            current = replacements[0]["source_document_id"]
            continue
        for link in links:
            if link["relationship_type"] in ("AMENDS", "PARTIALLY_AMENDS"):
                chain.append({**brief(link["source_document_id"]), "relation": link["relationship_type"],
                              "affected_sections": link.get("affected_sections")})
        if statuses[current] in ("SUPERSEDED", "HISTORICAL"):
            current = None
        break
    return {
        "queried_document_id": document_id, "as_of": utc_day(as_of).isoformat(),
        "operative_document_id": current, "operative_document": brief(current) if current else None,
        "is_superseded": statuses.get(document_id) == "SUPERSEDED", "chain": chain, "scope_notes": scopes,
    }


def _reference_type(prefix):
    """Only explicit, adjacent verbs can change status. Mere mentions are references."""
    tail = prefix[-140:].lower()
    if re.search(r"\b(not|never|may|might|if|proposed|would|could|unless|no)\b", tail):
        return RelationshipType.REFERENCES
    for verb, kind in [
        (r"partially amends|in partial modification of", RelationshipType.PARTIALLY_AMENDS),
        (r"supersedes|in supersession of", RelationshipType.SUPERSEDES),
        (r"replaces", RelationshipType.REPLACES),
        (r"amends", RelationshipType.AMENDS),
        (r"consolidates", RelationshipType.CONSOLIDATES),
    ]:
        if re.search(r"\b(?:" + verb + r")\s+(?:the\s+)?(?:circular\s+)?(?:no\.?\s*)?$", tail):
            return kind
    return RelationshipType.REFERENCES


def auto_detect_and_link_relationships() -> Dict[str, Any]:
    """Apply reviewed hash pairs and locate unambiguous identifiers in source passages."""
    db = get_sync_db()
    docs = list(db[Collections.DOCUMENTS].find({}, {"_id": 0}))
    hashes, codes = {}, {}
    for d in docs:
        hashes.setdefault(d.get("content_hash"), []).append(d)
        code = re.sub(r"\s+", "", d.get("version") or "").lower()
        if len(code) >= 6 and re.search(r"\d", code):
            codes.setdefault(code, []).append(d)

    created = []
    pairs = {(r["source_document_id"], r["target_document_id"])
             for r in db[Collections.DOCUMENT_RELATIONSHIPS].find({})}

    def add(src, dst, kind, date, evidence, meta):
        pair = src["document_id"], dst["document_id"]
        if pair in pairs or pair[0] == pair[1]:
            return
        try:
            link = create_relationship(*pair, kind, effective_from=date, evidence=evidence,
                                       metadata=meta, confidence=0.95 if meta["origin"] == "reviewed" else 0.8)
        except ValueError as error:
            logger.warning("Skipped inconsistent relationship %s", error)
            return
        pairs.add(pair)
        created.append(link.model_dump())

    records = json.loads(Path(__file__).with_name("reviewed_links.json").read_text(encoding="utf8"))
    for row in records:
        left, right = (hashes.get(row[k], []) for k in ("source_sha256", "target_sha256"))
        if len(left) == len(right) == 1:
            add(left[0], right[0], RelationshipType(row["relationship_type"]),
                datetime.fromisoformat(row["effective_from"]), row["evidence"],
                {"origin": "reviewed", **{k: row[k] for k in ("scope", "references", "source_clauses")}})

    patterns = [(re.compile(r"(?<![\w/])" + r"\s*".join(map(re.escape, code)) + r"(?![\w/-])", re.I), hits[0])
                for code, hits in codes.items() if len(hits) == 1 and len(code) <= 100]
    if patterns:
        for doc in docs:
            found = {}
            for c in db[Collections.CHUNKS].find(
                    {"document_id": doc["document_id"], "metadata.chunking_strategy": "structure_aware"},
                    {"text": 1, "chunk_id": 1, "chunk_type": 1, "page_start": 1}):
                if str(c.get("chunk_type", "")).lower() == "reference":
                    continue
                text = " ".join(c.get("text", "").split())
                for pattern, target in patterns:
                    tid = target["document_id"]
                    if tid == doc["document_id"] or (doc["document_id"], tid) in pairs:
                        continue
                    for match in pattern.finditer(text):
                        kind = _reference_type(text[:match.start()])
                        start = doc.get("effective_date") or doc.get("publication_date")
                        prior = target.get("effective_date") or target.get("publication_date")
                        if not start or not prior or utc_day(start) < utc_day(prior):
                            kind = RelationshipType.REFERENCES
                        if tid not in found or kind != RelationshipType.REFERENCES:
                            found[tid] = (target, kind, start, [text[max(0, match.start()-115):match.end()+90]],
                                          {"origin": "identifier", "page": c.get("page_start"),
                                           "chunk_id": c["chunk_id"]})
            for args in found.values():
                add(doc, *args)

    return {"documents_scanned": len(docs), "links_processed": len(created), "links": created,
            "reviewed_links": sum(x["metadata"]["origin"] == "reviewed" for x in created)}
