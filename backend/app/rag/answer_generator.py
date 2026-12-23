"""
Citation-Locked RAG Answer Generator for ReguLens.

Guarantees:
  - Every claim/citation links to a real retrieved chunk with doc_title, page/clause,
    source_type, binding_status, and exact_snippet.
  - Flags low-confidence answers or abstains (`abstained=True`, `INSUFFICIENT_EVIDENCE`)
    when retrieved evidence does not sufficiently support the question.
  - Warns when mixing non-binding financial literacy brochures/posters with binding
    Master Directions/circulars.
  - Supports: OpenAI, Google Gemini, local Ollama, and zero-API-key citation-locked
    extractive synthesis (`local_extractive`).
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx

from app.config import get_settings
from app.database import Collections, get_sync_db
from app.models.query import (
    AnswerStatus,
    AskRequest,
    AskResponse,
    Citation,
    QueryLog,
    SupersessionNote,
)
from app.rag.evidence_graph import build_evidence_graph
from app.rag.query_decomposer import decompose_query
from app.retrieval.hybrid_retriever import hybrid_retrieve
from app.retrieval.keyword_search import tokenize_query

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are ReguLens, a citation-locked regulatory intelligence assistant for Reserve Bank of India (RBI) documents.

STRICT RULES:
1. Answer ONLY from the numbered EVIDENCE blocks provided below. Never use external knowledge.
2. If evidence does not clearly answer the question, abstain: set "status": "INSUFFICIENT_EVIDENCE", "abstained": true, and explain why.
3. For EVERY claim, include a citation referencing the exact chunk_id, document_id, title, section/clause, page, and a verbatim exact_snippet copied from the evidence.
4. Distinguish legally BINDING instruments (master_direction, circular) from NON-BINDING financial literacy guidance (brochure, poster). When they differ, binding rules prevail.
5. Distinguish CURRENT rules from SUPERSEDED/HISTORICAL rules and explain amendments or supersessions explicitly.

OUTPUT FORMAT: Respond with valid JSON:
{
  "answer": "Concise grounded answer citing [E1], [E2]...",
  "status": "CURRENT|HISTORICAL|CONFLICTING|INSUFFICIENT_EVIDENCE",
  "abstained": false,
  "citations": [
    {
      "chunk_id": "...",
      "document_id": "...",
      "title": "Document title",
      "section": "Section/clause",
      "page": 1,
      "claim_supported": "Claim supported by this snippet",
      "exact_snippet": "Verbatim quote from evidence"
    }
  ],
  "supersession_notes": [
    {
      "description": "Description of supersession or amendment",
      "source_document_id": "...",
      "target_document_id": "..."
    }
  ]
}
"""

_SENT_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'₹])|\n+")


def _extract_best_snippet(text: str, query_tokens: List[str], max_len: int = 320) -> str:
    """Pick the most relevant sentence/window verbatim from a chunk."""
    clean = re.sub(r"\s+", " ", (text or "").replace("[PAGE", " [PAGE")).strip()
    if len(clean) <= max_len:
        return clean

    parts = [p.strip() for p in _SENT_SPLIT_RE.split(clean) if len(p.strip()) >= 25]
    if not parts:
        return clean[:max_len].strip() + "…"

    qset = set(query_tokens)
    best = max(
        parts,
        key=lambda p: (
            sum(1 for t in qset if t in p.lower()),
            1 if re.search(r"\b\d+(?:\.\d+)?%?\b", p) else 0,
        ),
    )
    if len(best) > max_len:
        return best[:max_len].strip() + "…"
    return best


def _score_chunk_relevance(question: str, chunk: Dict[str, Any]) -> float:
    """Compute bounded [0, 1] grounding relevance score using whole-token matching."""
    q_tokens = set(tokenize_query(question))
    if not q_tokens:
        return 0.0
    doc_tokens = set(tokenize_query(f"{chunk.get('section_title') or ''} {chunk.get('text') or ''}"))
    matched = len(q_tokens & doc_tokens)
    overlap = matched / len(q_tokens)
    vec = max(0.0, min(1.0, float(chunk.get("vector_score", 0.0) or 0.0)))
    kw_cov = max(0.0, min(1.0, float(chunk.get("token_coverage", 0.0) or 0.0)))
    if matched == 0 or (len(q_tokens) >= 4 and matched == 1):
        # Single incidental word overlap on a multi-word question (e.g. "rate") stays below abstention threshold
        return round(min(0.16, 0.25 * overlap + 0.15 * vec), 4)
    return round(min(1.0, 0.60 * overlap + 0.25 * max(kw_cov, overlap) + 0.15 * vec), 4)


def _format_evidence(chunks: List[Dict[str, Any]]) -> str:
    if not chunks:
        return "No evidence retrieved."

    parts = []
    for i, chunk in enumerate(chunks, 1):
        doc_status = chunk.get("document_status", "UNKNOWN")
        section = chunk.get("section_heading") or chunk.get("section_number", "")
        page_str = f"p.{chunk.get('page_start', '?')}" if chunk.get("page_start") else "p.?"
        binding = chunk.get("binding_status", "unknown")
        source_type = chunk.get("source_type", "unknown")

        pub_date = chunk.get("document_effective_date") or chunk.get("publication_date")
        date_str = (
            pub_date.strftime("%Y-%m-%d") if isinstance(pub_date, datetime)
            else str(pub_date)[:10] if pub_date else ""
        )

        parts.append(
            f"[E{i}]\n"
            f"chunk_id: {chunk.get('chunk_id', 'N/A')}\n"
            f"Document: {chunk.get('doc_title') or chunk.get('document_title', 'Unknown')} "
            f"(ID: {chunk.get('document_id', 'N/A')})\n"
            f"Source Type: {source_type} | Binding: {binding} | Status: {doc_status}\n"
            f"Section/Clause: {section} | Page: {page_str} | Effective: {date_str}\n"
            f"Text:\n{chunk.get('text', '')}\n"
            f"{'─' * 60}"
        )
    return "\n\n".join(parts)


def _call_openai(question: str, evidence_text: str, supersession_context: str, api_key: str, model: str) -> str:
    from openai import OpenAI
    client = OpenAI(api_key=api_key)
    user_message = (
        f"QUESTION: {question}\n\n"
        f"SUPERSESSION CONTEXT:\n{supersession_context}\n\n"
        f"EVIDENCE:\n{evidence_text}\n\n"
        "Answer strictly from the evidence and output valid JSON."
    )
    response = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
        temperature=0.1,
        response_format={"type": "json_object"},
    )
    return response.choices[0].message.content


def _call_gemini(question: str, evidence_text: str, supersession_context: str, api_key: str, model: str) -> str:
    import google.generativeai as genai
    genai.configure(api_key=api_key)
    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"QUESTION: {question}\n\n"
        f"SUPERSESSION CONTEXT:\n{supersession_context}\n\n"
        f"EVIDENCE:\n{evidence_text}\n\n"
        "Answer strictly from the evidence and output valid JSON."
    )
    candidates = [model]
    for fb in ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"]:
        if fb not in candidates:
            candidates.append(fb)

    last_error = None
    for cand in candidates:
        try:
            gemini_model = genai.GenerativeModel(cand)
            response = gemini_model.generate_content(prompt)
            return response.text
        except Exception as e:
            last_error = e
            logger.warning(f"Gemini model '{cand}' failed: {e}")
    raise RuntimeError(f"All Gemini models failed: {last_error}")


def _call_ollama(question: str, evidence_text: str, supersession_context: str, base_url: str, model: str) -> str:
    prompt = (
        f"{SYSTEM_PROMPT}\n\n"
        f"QUESTION: {question}\n\n"
        f"SUPERSESSION CONTEXT:\n{supersession_context}\n\n"
        f"EVIDENCE:\n{evidence_text}\n\n"
        "Answer strictly from the evidence and output ONLY valid JSON."
    )
    url = base_url.rstrip("/") + "/api/generate"
    with httpx.Client(timeout=60.0) as client:
        resp = client.post(
            url,
            json={
                "model": model,
                "prompt": prompt,
                "format": "json",
                "stream": False,
                "options": {"temperature": 0.1},
            },
        )
        resp.raise_for_status()
        return resp.json().get("response", "")


def _parse_llm_response(raw: str) -> Dict[str, Any]:
    text = (raw or "").strip()
    if text.startswith("```"):
        parts = text.split("```")
        if len(parts) >= 2:
            text = parts[1].strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
    try:
        return json.loads(text)
    except Exception:
        # Attempt to extract JSON object bounds
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except Exception:
                pass
        return {
            "answer": text,
            "status": "INSUFFICIENT_EVIDENCE",
            "abstained": False,
            "citations": [],
            "supersession_notes": [],
        }


def _build_supersession_context(retrieved_chunks: List[Dict[str, Any]]) -> tuple[str, List[SupersessionNote]]:
    db = get_sync_db()
    doc_ids = list({c.get("document_id") for c in retrieved_chunks if c.get("document_id")})
    if not doc_ids:
        return "No supersession information available.", []

    rels = list(
        db[Collections.DOCUMENT_RELATIONSHIPS].find(
            {"$or": [
                {"source_document_id": {"$in": doc_ids}},
                {"target_document_id": {"$in": doc_ids}},
            ]},
            {"_id": 0},
        )
    )
    if not rels:
        return "No supersession relationships found for retrieved documents.", []

    docs_map = {
        d["document_id"]: d.get("doc_title") or d.get("title", d["document_id"])
        for d in db[Collections.DOCUMENTS].find(
            {"document_id": {"$in": list(set(doc_ids) | {r.get("source_document_id") for r in rels} | {r.get("target_document_id") for r in rels})}},
            {"_id": 0, "document_id": 1, "title": 1, "doc_title": 1},
        )
    }

    lines = []
    notes: List[SupersessionNote] = []
    for rel in rels:
        src_title = docs_map.get(rel.get("source_document_id"), rel.get("source_document_id"))
        tgt_title = docs_map.get(rel.get("target_document_id"), rel.get("target_document_id"))
        eff = rel.get("effective_from") or rel.get("effective_date")
        eff_str = eff.strftime("%Y-%m-%d") if isinstance(eff, datetime) else (str(eff)[:10] if eff else "unspecified")
        desc = f"{src_title} {rel.get('relationship_type', '?')} {tgt_title} (effective from {eff_str})"
        lines.append(f"- {desc} [confidence: {rel.get('confidence', 0):.2f}]")
        notes.append(SupersessionNote(
            description=desc,
            source_document_id=rel.get("source_document_id"),
            target_document_id=rel.get("target_document_id"),
            relationship_type=rel.get("relationship_type"),
            effective_date=eff,
            effective_from=eff,
        ))
    return "\n".join(lines), notes


def _local_extractive_answer(
    question: str,
    ranked_chunks: List[tuple[float, Dict[str, Any]]],
    supersession_notes: List[SupersessionNote],
    min_score: float,
) -> Dict[str, Any]:
    """
    Deterministic citation-locked extractive synthesis requiring zero external API keys.
    Selects top-scoring chunks, quotes exact verbatim snippets per claim, distinguishes
    binding vs. non-binding guidance, and abstains cleanly when evidence is weak.
    """
    q_tokens = tokenize_query(question)
    top_score = ranked_chunks[0][0] if ranked_chunks else 0.0

    if not ranked_chunks or top_score < min_score:
        return {
            "answer": (
                "Insufficient evidence in the indexed RBI corpus to answer this question confidently. "
                f"(Top relevance score {top_score:.2f} is below the citation-lock threshold {min_score:.2f}.)"
            ),
            "status": "INSUFFICIENT_EVIDENCE",
            "abstained": True,
            "abstention_reason": (
                f"Low evidence support ({top_score:.2f} < {min_score:.2f}). "
                "Upload the relevant RBI Master Direction, circular, or brochure to answer accurately."
            ),
            "citations": [],
            "supersession_notes": [n.model_dump() for n in supersession_notes],
        }

    # Prefer binding instruments when scoring closely
    selected = ranked_chunks[:6]
    answer_lines: List[str] = []
    citations: List[Dict[str, Any]] = []
    seen_snippets = set()
    has_superseded = False
    has_binding = False
    has_guidance = False

    for score, chunk in selected:
        if score < max(min_score * 0.6, 0.05) and answer_lines:
            continue
        snippet = _extract_best_snippet(chunk.get("text", ""), q_tokens)
        snippet_key = re.sub(r"\s+", " ", snippet).strip().casefold()
        if not snippet_key or snippet_key in seen_snippets:
            continue

        doc_title = chunk.get("doc_title") or chunk.get("document_title") or "Unknown document"
        page = chunk.get("page_start") or chunk.get("page_number")
        section = chunk.get("section_heading") or chunk.get("section_number") or ""
        binding = chunk.get("binding_status") or "unknown"
        source_type = chunk.get("source_type") or "circular"
        doc_status = chunk.get("document_status") or "UNKNOWN"

        if doc_status in ("SUPERSEDED", "HISTORICAL", "AMENDED", "PARTIALLY_SUPERSEDED"):
            has_superseded = True
        if binding == "binding":
            has_binding = True
        if binding == "non_binding_guidance":
            has_guidance = True

        tag = "BINDING" if binding == "binding" else ("NON-BINDING GUIDANCE" if binding == "non_binding_guidance" else doc_status)
        loc = f"p.{page}" if page else "p.?"
        seen_snippets.add(snippet_key)
        reference = f"[E{len(citations) + 1}]"
        answer_lines.append(f'- "{snippet}" {reference}')
        citations.append({
            "chunk_id": chunk.get("chunk_id"),
            "document_id": chunk.get("document_id", ""),
            "title": doc_title,
            "doc_title": doc_title,
            "source_type": source_type,
            "binding_status": binding,
            "source_url": chunk.get("source_url"),
            "section": section,
            "clause": chunk.get("section_number") or section,
            "page": page,
            "document_status": doc_status,
            "effective_date": chunk.get("document_effective_date") or chunk.get("effective_date"),
            "claim_supported": f"Claim grounded in {source_type} ({tag}) provision at {loc}.",
            "exact_snippet": snippet,
            "text_excerpt": snippet,
            "confidence": round(score, 3),
        })
        if len(answer_lines) == 3:
            break

    if has_binding and has_guidance:
        status = "CONFLICTING"
    elif has_superseded and not has_binding:
        status = "HISTORICAL"
    else:
        status = "CURRENT"

    intro = "Relevant excerpts from the retrieved source documents:"
    if has_binding:
        intro = "Relevant excerpts from binding RBI provisions:"
    elif has_guidance:
        intro = "Relevant excerpts from non-binding RBI guidance:"
    if has_binding and has_guidance:
        intro = (
            "Both binding RBI provisions and non-binding guidance matched your question. "
            "Binding provisions are legally authoritative; relevant excerpts:"
        )

    return {
        "answer": intro + "\n\n" + "\n\n".join(answer_lines),
        "status": status,
        "abstained": False,
        "abstention_reason": None,
        "citations": citations,
        "supersession_notes": [n.model_dump() for n in supersession_notes],
    }


def _lock_citations(
    raw_citations: List[Dict[str, Any]],
    retrieved_chunks: List[Dict[str, Any]],
    question: str,
) -> List[Citation]:
    """Validate and enrich LLM citations strictly against retrieved chunks."""
    q_tokens = tokenize_query(question)
    by_chunk = {c.get("chunk_id"): c for c in retrieved_chunks if c.get("chunk_id")}
    by_doc: Dict[str, List[Dict[str, Any]]] = {}
    for c in retrieved_chunks:
        by_doc.setdefault(c.get("document_id", ""), []).append(c)

    locked: List[Citation] = []
    for raw in raw_citations:
        chunk = by_chunk.get(raw.get("chunk_id"))
        if chunk is None:
            doc_chunks = by_doc.get(raw.get("document_id", ""))
            chunk = doc_chunks[0] if doc_chunks else None
        if chunk is None:
            # Drop hallucinated citations not backed by retrieved evidence
            continue

        verbatim = raw.get("exact_snippet") or raw.get("text_excerpt") or _extract_best_snippet(chunk.get("text", ""), q_tokens)
        # Ensure snippet actually comes from chunk text (soft containment check)
        chunk_norm = re.sub(r"\s+", " ", (chunk.get("text") or "").lower())
        snip_norm = re.sub(r"\s+", " ", verbatim.lower()).strip(" .…\"")
        if snip_norm and len(snip_norm) > 25 and snip_norm[:35] not in chunk_norm:
            verbatim = _extract_best_snippet(chunk.get("text", ""), q_tokens)

        doc_title = chunk.get("doc_title") or chunk.get("document_title") or raw.get("title", "")
        page = chunk.get("page_start") or chunk.get("page_number") or raw.get("page")
        section = chunk.get("section_heading") or chunk.get("section_number") or raw.get("section") or ""
        score = _score_chunk_relevance(question, chunk)

        locked.append(Citation(
            document_id=chunk.get("document_id", ""),
            title=doc_title,
            doc_title=doc_title,
            issuer=chunk.get("document_issuer") or chunk.get("metadata", {}).get("issuer"),
            source_type=chunk.get("source_type") or chunk.get("metadata", {}).get("source_type"),
            binding_status=chunk.get("binding_status") or chunk.get("metadata", {}).get("binding_status"),
            source_url=chunk.get("source_url") or chunk.get("metadata", {}).get("source_url"),
            section=section,
            clause=raw.get("clause") or chunk.get("section_number") or section,
            page=page,
            chunk_id=chunk.get("chunk_id"),
            effective_date=chunk.get("document_effective_date") or chunk.get("effective_date"),
            document_status=chunk.get("document_status"),
            claim_supported=raw.get("claim_supported") or f"Supported by {doc_title} (p.{page or '?'})",
            text_excerpt=verbatim,
            exact_snippet=verbatim,
            confidence=raw.get("confidence") or score,
        ))
    return locked


class AnswerGenerator:
    """Main citation-locked RAG answer generator."""

    def __init__(self, embedding_provider=None):
        self.embedding_provider = embedding_provider
        self.settings = get_settings()

    def answer(self, request: AskRequest) -> AskResponse:
        start_time = time.time()
        min_score = self.settings.citation_min_score

        decomposed = decompose_query(request.question)
        base_filters = dict(request.filters or {})
        if request.document_id:
            base_filters["document_id"] = request.document_id

        all_chunks: List[Dict[str, Any]] = []
        seen_chunk_ids = set()

        for subq in decomposed.subqueries:
            query_embedding = []
            if self.embedding_provider:
                try:
                    query_embedding = self.embedding_provider.embed_query(subq.query)
                except Exception as e:
                    logger.warning(f"Embedding failed for sub-query: {e}")

            merged_filters = dict(base_filters)
            for k, v in (subq.filters or {}).items():
                if k not in merged_filters and k != "year":
                    merged_filters[k] = v

            results = hybrid_retrieve(
                query=subq.query,
                query_embedding=query_embedding,
                top_k=request.top_k,
                filters=merged_filters,
                include_superseded=request.include_superseded,
            )

            for chunk in results:
                if chunk["chunk_id"] not in seen_chunk_ids:
                    seen_chunk_ids.add(chunk["chunk_id"])
                    all_chunks.append(chunk)

        if not all_chunks:
            elapsed = (time.time() - start_time) * 1000
            return AskResponse(
                question=request.question,
                answer="Insufficient evidence to determine the answer. No relevant documents were found in the corpus.",
                status=AnswerStatus.INSUFFICIENT_EVIDENCE,
                confidence=0.0,
                abstained=True,
                abstention_reason="No matching chunks retrieved from the indexed corpus.",
                document_id_filter=request.document_id,
                citations=[],
                latency_ms=elapsed,
                generation_mode="abstained",
            )

        # Rank chunks by combined grounding relevance score
        ranked_chunks = sorted(
            [(_score_chunk_relevance(request.question, c), c) for c in all_chunks],
            key=lambda x: x[0],
            reverse=True,
        )
        top_score = ranked_chunks[0][0]
        ordered_chunks = [c for _, c in ranked_chunks]

        # Build supersession context
        supersession_context, db_sup_notes = _build_supersession_context(ordered_chunks)

        # Detect guidance vs. binding-rule mix warning
        binding_present = any(c.get("binding_status") == "binding" for c in ordered_chunks[:6])
        guidance_present = any(c.get("binding_status") == "non_binding_guidance" for c in ordered_chunks[:6])
        drift_warnings: List[str] = []
        if binding_present and guidance_present:
            drift_warnings.append(
                "Evidence mixes non-binding RBI financial literacy guidance (brochure/poster) with binding "
                "Master Directions/circulars. Binding instruments are legally authoritative."
            )
        if any(c.get("document_status") in ("SUPERSEDED", "AMENDED", "PARTIALLY_SUPERSEDED") for c in ordered_chunks[:6]):
            drift_warnings.append(
                "One or more retrieved sources are marked SUPERSEDED or AMENDED. Check the supersession notes before relying on them."
            )

        # Hard low-confidence abstention gate
        if top_score < min_score:
            elapsed = (time.time() - start_time) * 1000
            return AskResponse(
                question=request.question,
                answer=(
                    "Insufficient evidence in the indexed RBI corpus to answer this question reliably. "
                    f"(Best grounding score {top_score:.2f} < threshold {min_score:.2f}.)"
                ),
                status=AnswerStatus.INSUFFICIENT_EVIDENCE,
                confidence=round(top_score, 3),
                abstained=True,
                abstention_reason=(
                    f"Retrieved passages had insufficient overlap with the question ({top_score:.2f} < {min_score:.2f})."
                ),
                document_id_filter=request.document_id,
                drift_warnings=drift_warnings,
                citations=[],
                evidence=[self._format_evidence_item(sc, c) for sc, c in ranked_chunks[:6]],
                related_documents=self._get_related_docs(ordered_chunks),
                supersession_notes=db_sup_notes,
                latency_ms=elapsed,
                retrieved_chunk_ids=list(seen_chunk_ids),
                generation_mode="abstained",
            )

        # Call configured LLM or local citation-locked extractive synthesizer
        evidence_text = _format_evidence(ordered_chunks[:12])
        raw_response, gen_mode = self._call_llm(
            request.question, evidence_text, supersession_context, ranked_chunks, db_sup_notes, min_score
        )
        parsed = raw_response if isinstance(raw_response, dict) else _parse_llm_response(raw_response)

        # Lock citations to exact retrieved chunks
        raw_cites = parsed.get("citations", [])
        citations = _lock_citations(raw_cites, ordered_chunks, request.question)
        if not citations and not parsed.get("abstained"):
            # Guarantee every non-abstained answer carries verbatim evidence citations
            fallback_ext = _local_extractive_answer(request.question, ranked_chunks, db_sup_notes, min_score)
            citations = _lock_citations(fallback_ext.get("citations", []), ordered_chunks, request.question)

        abstained = bool(parsed.get("abstained", False))
        status_str = parsed.get("status", "CURRENT")
        try:
            status = AnswerStatus(status_str)
        except ValueError:
            status = AnswerStatus.INSUFFICIENT_EVIDENCE
        if status == AnswerStatus.INSUFFICIENT_EVIDENCE and not citations:
            abstained = True

        # Merge supersession notes
        sup_notes = list(db_sup_notes)
        seen_desc = {n.description for n in sup_notes}
        for sn in parsed.get("supersession_notes", []):
            desc = sn.get("description", "")
            if desc and desc not in seen_desc:
                seen_desc.add(desc)
                sup_notes.append(SupersessionNote(
                    description=desc,
                    source_document_id=sn.get("source_document_id"),
                    target_document_id=sn.get("target_document_id"),
                    relationship_type=sn.get("relationship_type"),
                ))

        # Confidence combines top chunk grounding & citation coverage
        citation_bonus = min(0.15, 0.05 * len(citations))
        confidence = round(min(1.0, top_score + (0.0 if abstained else citation_bonus)), 3)

        evidence_graph = build_evidence_graph(
            question=request.question,
            retrieved_chunks=ordered_chunks,
            citations=[c.model_dump() for c in citations],
            subqueries=[sq.query for sq in decomposed.subqueries],
        )

        elapsed = (time.time() - start_time) * 1000
        self._log_query(request.question, ordered_chunks, parsed.get("answer", ""), citations, confidence, abstained, elapsed)

        return AskResponse(
            question=request.question,
            answer=parsed.get("answer", "No answer generated."),
            status=status,
            confidence=confidence,
            abstained=abstained,
            abstention_reason=parsed.get("abstention_reason"),
            document_id_filter=request.document_id,
            drift_warnings=drift_warnings,
            citations=citations,
            evidence=[self._format_evidence_item(sc, c) for sc, c in ranked_chunks[:10]],
            related_documents=self._get_related_docs(ordered_chunks),
            supersession_notes=sup_notes,
            evidence_graph=evidence_graph,
            latency_ms=elapsed,
            retrieved_chunk_ids=[c["chunk_id"] for _, c in ranked_chunks[:15]],
            generation_mode=gen_mode,
        )

    def _format_evidence_item(self, score: float, c: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "chunk_id": c.get("chunk_id"),
            "document_id": c.get("document_id"),
            "document_title": c.get("doc_title") or c.get("document_title", ""),
            "doc_title": c.get("doc_title") or c.get("document_title", ""),
            "source_type": c.get("source_type"),
            "binding_status": c.get("binding_status"),
            "source_url": c.get("source_url"),
            "section_number": c.get("section_number", ""),
            "section_title": c.get("section_title", ""),
            "section_heading": c.get("section_heading", ""),
            "page_start": c.get("page_start"),
            "page_number": c.get("page_number") or c.get("page_start"),
            "document_status": c.get("document_status", ""),
            "text": (c.get("text", "") or "")[:360],
            "score": round(score, 3),
        }

    def _call_llm(
        self,
        question: str,
        evidence_text: str,
        supersession_context: str,
        ranked_chunks: List[tuple[float, Dict[str, Any]]],
        db_sup_notes: List[SupersessionNote],
        min_score: float,
    ) -> tuple[Any, str]:
        settings = self.settings
        provider = (settings.llm_provider or "local_extractive").lower().strip()

        if provider == "local_extractive":
            return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score), "local_extractive"

        if provider == "ollama":
            try:
                raw = _call_ollama(question, evidence_text, supersession_context, settings.ollama_base_url, settings.ollama_llm_model)
                return raw, f"ollama:{settings.ollama_llm_model}"
            except Exception as e:
                logger.warning(f"Ollama LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score), "local_extractive_fallback"

        if provider == "openai" and settings.llm_api_key:
            try:
                return _call_openai(question, evidence_text, supersession_context, settings.llm_api_key, settings.llm_model), f"openai:{settings.llm_model}"
            except Exception as e:
                logger.warning(f"OpenAI LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score), "local_extractive_fallback"

        if provider == "gemini" and settings.llm_api_key:
            try:
                return _call_gemini(question, evidence_text, supersession_context, settings.llm_api_key, settings.llm_model), f"gemini:{settings.llm_model}"
            except Exception as e:
                logger.warning(f"Gemini LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score), "local_extractive_fallback"

        return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score), "local_extractive_fallback"

    def _get_related_docs(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        db = get_sync_db()
        doc_ids = list({c.get("document_id") for c in chunks if c.get("document_id")})
        return list(db[Collections.DOCUMENTS].find(
            {"document_id": {"$in": doc_ids}},
            {
                "_id": 0, "document_id": 1, "title": 1, "doc_title": 1, "issuer": 1,
                "status": 1, "source_type": 1, "binding_status": 1, "source_url": 1,
                "publication_date": 1, "effective_date": 1,
            },
        ))

    def _log_query(
        self,
        query: str,
        chunks: List[Dict],
        answer: str,
        citations: List[Citation],
        confidence: float,
        abstained: bool,
        latency_ms: float,
    ) -> None:
        try:
            db = get_sync_db()
            log = QueryLog(
                query=query,
                retrieved_chunks=[c.get("chunk_id", "") for c in chunks],
                retrieved_documents=list({c.get("document_id", "") for c in chunks}),
                answer=answer,
                citations=[c.model_dump() for c in citations],
                confidence=confidence,
                abstained=abstained,
                latency=latency_ms,
            )
            db[Collections.QUERY_LOGS].insert_one(log.model_dump())
        except Exception as e:
            logger.warning(f"Failed to log query: {e}")
