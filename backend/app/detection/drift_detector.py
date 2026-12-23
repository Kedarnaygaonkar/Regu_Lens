"""
Guidance vs. Binding-Rule Drift Detector & Audit Exporter for ReguLens.

Compares non-binding RBI financial literacy material (brochures, booklets, posters)
against binding regulatory instruments (Master Directions, circulars) to flag:
  - CONFLICT: numeric/timeline or modal (shall/must vs. may/should) discrepancies on the same topic
  - GAP: binding borrower-protection/compliance rules absent from awareness material
  - STALE_GUIDANCE: guidance predating or referencing superseded/amended binding rules

Also exports combined detection + evaluation reports as Markdown or JSON.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from app.database import Collections, get_sync_db

logger = logging.getLogger(__name__)

# Domain topic rules used for structured RBI drift comparison
TOPIC_RULES: List[Dict[str, Any]] = [
    {
        "topic": "unauthorized_electronic_liability",
        "label": "Zero / Limited Liability for Unauthorised Electronic Transactions",
        "keywords": ["unauthorised", "unauthorized", "zero liability", "3 working days", "three working days", "4 to 7", "10 working days", "shadow reversal"],
        "binding_must_have": ["working days", "liability"],
        "key_numbers_pattern": re.compile(r"\b(\d+)\s*(?:working\s+days?|days?|hours?)\b", re.IGNORECASE),
    },
    {
        "topic": "key_facts_statement_kfs",
        "label": "Key Facts Statement (KFS) & Annual Percentage Rate (APR)",
        "keywords": ["key facts statement", "kfs", "annual percentage rate", "apr", "3 working days", "validity period", "all-inclusive"],
        "binding_must_have": ["kfs", "apr"],
        "key_numbers_pattern": re.compile(r"\b(\d+)\s*(?:working\s+days?|days?|percent|%)\b", re.IGNORECASE),
    },
    {
        "topic": "penal_charges",
        "label": "Fair Lending — Penal Charges (No Penal Interest / No Capitalisation)",
        "keywords": ["penal charge", "penal interest", "capitalis", "capitaliz", "compounding", "credit discipline", "loan account"],
        "binding_must_have": ["penal charge", "capitalis"],
        "key_numbers_pattern": re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:%|percent|basis points|bps|days?)\b", re.IGNORECASE),
    },
    {
        "topic": "kyc_periodic_update",
        "label": "KYC / Periodic Updation & V-CIP",
        "keywords": ["know your customer", "kyc", "v-cip", "video", "ovd", "officially valid document", "high risk", "medium risk", "low risk", "re-kyc", "periodic updat"],
        "binding_must_have": ["kyc", "ovd"],
        "key_numbers_pattern": re.compile(r"\b(\d+)\s*(?:years?|months?|days?)\b", re.IGNORECASE),
    },
    {
        "topic": "ombudsman_grievance",
        "label": "Integrated Ombudsman & Grievance Redressal (30-day rule)",
        "keywords": ["ombudsman", "cms.rbi.org.in", "14448", "30 days", "grievance", "complaint", "redressal", "internal ombudsman"],
        "binding_must_have": ["ombudsman", "complaint"],
        "key_numbers_pattern": re.compile(r"\b(\d+)\s*(?:days?|hours?|years?|lakh|crore)\b", re.IGNORECASE),
    },
    {
        "topic": "digital_fraud_cyber",
        "label": "Digital Payment Safety, OTP & Cyber Hygiene",
        "keywords": ["otp", "pin", "cvv", "phishing", "kyc scam", "qr code", "screen sharing", "cybercrime.gov.in", "1930", "fraud"],
        "binding_must_have": ["otp", "fraud"],
        "key_numbers_pattern": re.compile(r"\b(1930|14448|\d+\s*(?:hours?|days?|%))\b", re.IGNORECASE),
    },
]

_PROHIBITION_RE = re.compile(r"\b(?:shall not|must not|prohibited|cannot|no further interest|do not|never)\b", re.IGNORECASE)
_PERMISSIVE_RE = re.compile(r"\b(?:may|can|should|advised|encouraged|prefer)\b", re.IGNORECASE)


def _iso(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        return val.isoformat()[:10]
    return str(val)[:10]


def _extract_matching_snippets(chunks: List[Dict[str, Any]], keywords: List[str], max_snips: int = 3) -> List[Dict[str, Any]]:
    hits = []
    for c in chunks:
        text = c.get("text") or ""
        low = text.lower()
        score = sum(1 for kw in keywords if kw in low)
        if score >= 1:
            hits.append((score, c))
    hits.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, c in hits[:max_snips]:
        meta = c.get("metadata") or {}
        out.append({
            "document_id": c.get("document_id"),
            "doc_title": meta.get("doc_title") or c.get("document_id"),
            "source_type": c.get("source_type") or meta.get("source_type"),
            "binding_status": c.get("binding_status") or meta.get("binding_status"),
            "page": c.get("page_start") or meta.get("page_number"),
            "section": meta.get("section_heading") or c.get("section_number") or "",
            "match_score": score,
            "snippet": (c.get("text") or "")[:320].replace("\n", " ").strip(),
        })
    return out


def _extract_numbers(snippets: List[Dict[str, Any]], pattern: re.Pattern) -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = {}
    for s in snippets:
        vals = sorted({m.group(0).lower().strip() for m in pattern.finditer(s["snippet"])})
        if vals:
            found[s["doc_title"]] = vals
    return found


def run_drift_check(persist: bool = True) -> Dict[str, Any]:
    """
    Execute guidance vs. binding-rule drift analysis across the indexed corpus.
    """
    db = get_sync_db()
    from app.detection.supersession_engine import version_snapshot
    statuses, eligible, _ = version_snapshot()
    docs = list(db[Collections.DOCUMENTS].find({"document_id": {"$in": list(eligible)}}, {"_id": 0}))
    chunks = list(
        db[Collections.CHUNKS].find(
            {"metadata.chunking_strategy": "structure_aware"},
            {"_id": 0, "embedding": 0},
        )
    )

    guidance_docs = [
        d for d in docs
        if d.get("binding_status") == "non_binding_guidance"
        or d.get("source_type") in ("brochure", "poster")
    ]
    binding_docs = [
        d for d in docs
        if d.get("binding_status") == "binding"
        or d.get("source_type") in ("master_direction", "circular")
    ]

    # Keep changed documents available for stale-reference warnings, not as current evidence.
    guidance_docs = [d for d in guidance_docs if d["status"] not in ("SUPERSEDED", "HISTORICAL")]
    guidance_ids = {d["document_id"] for d in guidance_docs}
    binding_ids = {d["document_id"] for d in binding_docs if statuses[d["document_id"]] not in ("SUPERSEDED", "HISTORICAL")}

    guidance_chunks = [c for c in chunks if c.get("document_id") in guidance_ids]
    binding_chunks = [c for c in chunks if c.get("document_id") in binding_ids]

    findings: List[Dict[str, Any]] = []

    # 1. Topic-based conflict & gap checks
    for rule in TOPIC_RULES:
        g_hits = _extract_matching_snippets(guidance_chunks, rule["keywords"])
        b_hits = _extract_matching_snippets(binding_chunks, rule["keywords"])

        if b_hits and not g_hits:
            findings.append({
                "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                "finding_type": "GAP",
                "severity": "MEDIUM",
                "topic": rule["topic"],
                "title": f"Missing in literacy guidance: {rule['label']}",
                "description": (
                    "Binding RBI Master Directions/circulars contain enforceable rules on this topic, "
                    "but no matching guidance was found in the ingested brochures or posters."
                ),
                "binding_evidence": b_hits[:2],
                "guidance_evidence": [],
                "recommendation": "Update financial literacy brochures/posters to reflect current binding RBI rules.",
            })
            continue

        if g_hits and not b_hits:
            findings.append({
                "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                "finding_type": "GAP",
                "severity": "LOW",
                "topic": rule["topic"],
                "title": f"No binding instrument indexed for: {rule['label']}",
                "description": (
                    "Awareness brochures/posters discuss this topic, but no corresponding binding "
                    "Master Direction or circular is indexed in the corpus yet."
                ),
                "binding_evidence": [],
                "guidance_evidence": g_hits[:2],
                "recommendation": "Ingest the authoritative RBI circular/Master Direction to lock answers to binding text.",
            })
            continue

        if g_hits and b_hits:
            g_nums = _extract_numbers(g_hits, rule["key_numbers_pattern"])
            b_nums = _extract_numbers(b_hits, rule["key_numbers_pattern"])
            g_flat = {v for vals in g_nums.values() for v in vals}
            b_flat = {v for vals in b_nums.values() for v in vals}

            # Check numeric/timeline mismatch
            if g_flat and b_flat and g_flat.isdisjoint(b_flat):
                findings.append({
                    "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                    "finding_type": "CONFLICT",
                    "severity": "HIGH",
                    "topic": rule["topic"],
                    "title": f"Timeline / figure mismatch: {rule['label']}",
                    "description": (
                        f"Guidance cites {sorted(g_flat)} while binding rules cite {sorted(b_flat)}."
                    ),
                    "binding_evidence": b_hits[:2],
                    "guidance_evidence": g_hits[:2],
                    "recommendation": "Verify exact clause and supersede outdated figures in guidance material; always follow binding text.",
                })
            # Check strictness / modal drift (prohibition in binding vs permissive only in guidance)
            binding_strict = any(_PROHIBITION_RE.search(h["snippet"]) for h in b_hits)
            guidance_soft = any(_PERMISSIVE_RE.search(h["snippet"]) for h in g_hits) and not any(
                _PROHIBITION_RE.search(h["snippet"]) for h in g_hits
            )
            if binding_strict and guidance_soft:
                findings.append({
                    "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                    "finding_type": "CONFLICT",
                    "severity": "MEDIUM",
                    "topic": rule["topic"],
                    "title": f"Obligation wording drift: {rule['label']}",
                    "description": (
                        "Binding RBI direction uses mandatory/prohibitive wording ('shall not / must not / prohibited'), "
                        "whereas guidance brochure uses advisory language ('may / should / advised')."
                    ),
                    "binding_evidence": b_hits[:2],
                    "guidance_evidence": g_hits[:2],
                    "recommendation": "Treat the binding Master Direction / circular wording as legally controlling.",
                })

            # Check if a guidance document predates the newest matching binding document
            g_dates = [
                _iso(d.get("effective_date") or d.get("publication_date"))
                for d in guidance_docs
                if d["document_id"] in {h["document_id"] for h in g_hits}
            ]
            b_dates = [
                _iso(d.get("effective_date") or d.get("publication_date"))
                for d in binding_docs
                if d["document_id"] in {h["document_id"] for h in b_hits}
            ]
            g_valid = [x for x in g_dates if x]
            b_valid = [x for x in b_dates if x]
            if g_valid and b_valid and max(b_valid) > max(g_valid):
                findings.append({
                    "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                    "finding_type": "STALE_GUIDANCE",
                    "severity": "MEDIUM",
                    "topic": rule["topic"],
                    "title": f"Guidance predates newer binding rule: {rule['label']}",
                    "description": (
                        f"Latest brochure/poster date ({max(g_valid)}) is earlier than the effective date "
                        f"of the binding RBI instrument ({max(b_valid)})."
                    ),
                    "binding_evidence": b_hits[:2],
                    "guidance_evidence": g_hits[:2],
                    "recommendation": "Review brochure/poster against the newer binding direction for updated disclosures.",
                })

    # 2. Check superseded/amended binding rules referenced in relationships
    superseded_docs = [d for d in binding_docs if d.get("status") in ("SUPERSEDED", "AMENDED", "PARTIALLY_SUPERSEDED")]
    if superseded_docs and guidance_docs:
        for sdoc in superseded_docs:
            ref_token = (sdoc.get("version") or "").strip().lower()
            if not ref_token or len(ref_token) < 6:
                continue
            for gc in guidance_chunks:
                if ref_token in (gc.get("text") or "").lower():
                    findings.append({
                        "finding_id": f"drift_{uuid.uuid4().hex[:8]}",
                        "finding_type": "STALE_GUIDANCE",
                        "severity": "HIGH",
                        "topic": "superseded_reference",
                        "title": f"Guidance cites {sdoc.get('status')} reference {sdoc.get('version')}",
                        "description": (
                            f"Non-binding document '{gc.get('metadata', {}).get('doc_title', gc.get('document_id'))}' "
                            f"references '{sdoc.get('doc_title') or sdoc.get('title')}', which is marked {sdoc.get('status')}."
                        ),
                        "binding_evidence": [{"document_id": sdoc["document_id"], "doc_title": sdoc.get("doc_title") or sdoc.get("title"), "status": sdoc.get("status"), "snippet": f"Reference {sdoc.get('version')} is {sdoc.get('status')}."}],
                        "guidance_evidence": [{"document_id": gc.get("document_id"), "doc_title": gc.get("metadata", {}).get("doc_title"), "page": gc.get("page_start"), "snippet": (gc.get("text") or "")[:280]}],
                        "recommendation": "Replace superseded circular citation with the current consolidating Master Direction.",
                    })

    summary = {
        "total_documents": len(docs),
        "binding_documents": len(binding_docs),
        "guidance_documents": len(guidance_docs),
        "total_findings": len(findings),
        "conflicts": sum(1 for f in findings if f["finding_type"] == "CONFLICT"),
        "gaps": sum(1 for f in findings if f["finding_type"] == "GAP"),
        "stale_guidance": sum(1 for f in findings if f["finding_type"] == "STALE_GUIDANCE"),
        "high_severity": sum(1 for f in findings if f["severity"] == "HIGH"),
    }

    report = {
        "report_id": f"drift_report_{uuid.uuid4().hex[:8]}",
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "summary": summary,
        "findings": findings,
        "corpus_breakdown": {
            "binding": [
                {"document_id": d["document_id"], "title": d.get("doc_title") or d.get("title"), "source_type": d.get("source_type"), "status": d.get("status"), "effective_date": _iso(d.get("effective_date"))}
                for d in binding_docs
            ],
            "non_binding_guidance": [
                {"document_id": d["document_id"], "title": d.get("doc_title") or d.get("title"), "source_type": d.get("source_type"), "status": d.get("status"), "effective_date": _iso(d.get("effective_date"))}
                for d in guidance_docs
            ],
        },
    }

    if persist:
        db[Collections.DRIFT_REPORTS].insert_one({**report})
        report.pop("_id", None)

    return report


def build_audit_payload() -> Dict[str, Any]:
    """Combine drift detection, duplicates, supersession relationships, and evaluation results."""
    db = get_sync_db()
    drift = run_drift_check(persist=False)
    duplicates = list(db[Collections.DUPLICATE_GROUPS].find({}, {"_id": 0}))
    relationships = list(db[Collections.DOCUMENT_RELATIONSHIPS].find({}, {"_id": 0}))
    eval_results = list(db[Collections.EVALUATION_RESULTS].find({}, {"_id": 0}))

    # Aggregate evaluation metrics per system
    from app.models.evaluation import average_metric
    eval_summary: Dict[str, Dict[str, Any]] = {}
    for sys_name in ("regulens", "naive_rag"):
        sys_rows = [r for r in eval_results if r.get("system_name") == sys_name]
        if not sys_rows:
            continue
        n = len(sys_rows)
        keys = [
            "recall_at_k", "precision_at_k", "mrr", "groundedness",
            "answer_correctness", "citation_accuracy", "supersession_accuracy",
            "cross_document_accuracy", "latency_ms",
        ]
        eval_summary[sys_name] = {
            "total_cases": n,
            "metrics": {
                k: average_metric(sys_rows, k)
                for k in keys
            },
        }

    return {
        "audit_generated_at": datetime.utcnow().isoformat() + "Z",
        "service": "ReguLens Audit Export",
        "drift_detection": drift,
        "relationships": {
            "total": len(relationships),
            "items": relationships,
        },
        "duplicates": {
            "total_groups": len(duplicates),
            "items": duplicates,
        },
        "evaluation": {
            "summary": eval_summary,
            "results": eval_results,
        },
    }


def render_audit_markdown(payload: Dict[str, Any]) -> str:
    """Render audit payload as clean Markdown report."""
    drift = payload["drift_detection"]
    s = drift["summary"]
    lines = [
        "# ReguLens Regulatory Audit Report",
        "",
        f"- **Generated at**: {payload['audit_generated_at']}",
        f"- **Total Documents**: {s['total_documents']} ({s['binding_documents']} binding, {s['guidance_documents']} non-binding guidance)",
        f"- **Drift Findings**: {s['total_findings']} (Conflicts: {s['conflicts']}, Gaps: {s['gaps']}, Stale Guidance: {s['stale_guidance']}, High Severity: {s['high_severity']})",
        f"- **Document Relationships**: {payload['relationships']['total']}",
        f"- **Duplicate Groups**: {payload['duplicates']['total_groups']}",
        "",
        "## 1. Guidance vs. Binding-Rule Drift Findings",
        "",
    ]

    if not drift["findings"]:
        lines.append("_No drift findings detected._")
    else:
        for i, f in enumerate(drift["findings"], 1):
            lines.extend([
                f"### {i}. [{f['severity']}] {f['finding_type']} — {f['title']}",
                "",
                f"{f['description']}",
                "",
                f"**Recommendation**: {f['recommendation']}",
                "",
            ])
            if f.get("binding_evidence"):
                lines.append("**Binding Evidence:**")
                for b in f["binding_evidence"]:
                    lines.append(f"- *{b.get('doc_title')}* (p.{b.get('page', '?')}): \"{b.get('snippet', '')[:220]}\"")
                lines.append("")
            if f.get("guidance_evidence"):
                lines.append("**Guidance Evidence:**")
                for g in f["guidance_evidence"]:
                    lines.append(f"- *{g.get('doc_title')}* (p.{g.get('page', '?')}): \"{g.get('snippet', '')[:220]}\"")
                lines.append("")

    lines.extend(["## 2. Evaluation Summary", ""])
    eval_sum = payload["evaluation"]["summary"]
    if not eval_sum:
        lines.append("_No evaluation results stored yet._")
    else:
        lines.append("| System | Cases | Recall@K | Precision@K | MRR | Quote fidelity | Verified source coverage | Latency (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for sys_name, info in eval_sum.items():
            m = info["metrics"]
            lines.append(
                f"| {sys_name} | {info['total_cases']} | {m['recall_at_k']:.2%} | "
                f"{m['precision_at_k']:.2%} | {m['mrr']:.2%} | {m['groundedness']:.2%} | "
                f"{m['citation_accuracy']:.2%} | {m['latency_ms']:.1f} |"
            )

    lines.extend(["", "## 3. Supersession & Relationship Links", ""])
    rels = payload["relationships"]["items"]
    if not rels:
        lines.append("_No relationships recorded._")
    else:
        for r in rels:
            eff = r.get("effective_from") or r.get("effective_date") or "unspecified"
            lines.append(
                f"- `{r.get('source_document_id')}` **--[{r.get('relationship_type')}]-->** "
                f"`{r.get('target_document_id')}` (effective_from: {str(eff)[:10]}, confidence: {r.get('confidence', 0):.2f})"
            )

    return "\n".join(lines) + "\n"
