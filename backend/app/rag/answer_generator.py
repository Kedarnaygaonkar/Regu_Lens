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

from collections import Counter
from functools import lru_cache
import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional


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
from app.retrieval.local_index import current_index
from app.retrieval.hybrid_retriever import document_catalog
from app.rag.verified import verified, restore
from app.rag.facets import additional_evidence
from app.rag.authority import authority_examples
from app.rag.synthesis import authority_summary, synthesize, focus_quotes, definition_schedule
from app.rag.source_planner import source_plan, diversify, VERSION, COMPARE, topics, ambiguous_source
from app.rag.evidence_graph import build_evidence_graph
from app.rag.query_decomposer import decompose_query, SubQuery
from app.detection.supersession_engine import utc_day, version_snapshot
from app.retrieval.hybrid_retriever import hybrid_retrieve
from app.retrieval.keyword_search import source_tokens, tokenize_query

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


@lru_cache(maxsize=2048)
def _sentence_parts(text):
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean, tuple((p.strip(), p.strip().lower()) for p in _SENT_SPLIT_RE.split(clean) if len(p.strip()) >= 25)


def _extract_best_snippet(text: str, query_tokens: List[str], max_len: int = 320, subjects=()) -> str:
    """Pick the most relevant sentence/window verbatim from a chunk."""
    clean, parts = _sentence_parts(text)
    if len(clean) <= max_len or not parts:
        return clean
    qset = set(query_tokens)
    tests = [re.compile(r"\b" + re.escape(t) + r"s?\b", re.I) for t in subjects]
    best = max(parts, key=lambda p: (
        sum(bool(test.search(p[0])) for test in tests),
        sum(t in p[1] for t in qset),
        bool(re.search(r"\b\d+(?:\.\d+)?%?\b", p[0])),
    ))[0]
    if len(best) > max_len:
        # Choose a complete-word window with the strongest query overlap.
        windows = []
        for start in range(0, len(best), max_len // 2):
            left = best.find(" ", start) + 1 if start else 0
            right = best.rfind(" ", left, left + max_len) if left + max_len < len(best) else len(best)
            if right > left:
                windows.append(best[left:right].strip())
        return max(windows or [best], key=lambda w: (sum(bool(test.search(w)) for test in tests), len(qset.intersection(tokenize_query(w)))))
    return best


@lru_cache(maxsize=8192)
@lru_cache(maxsize=8192)
def _root(word):
    """Conservative inflection matching for source-scoped English excerpts."""
    if len(word) >= 7 and word.endswith(("isation", "ization", "ise", "ize")):
        return re.sub(r"i[sz](?:ation|e)$", "", word)
    if len(word) >= 7:
        for suffix in ("ion", "ing", "ed"):
            if suffix == "ion" and not word.endswith("ation"):
                continue
            if word.endswith(suffix) and len(word) - len(suffix) >= 4:
                return word[:-len(suffix)]
        if word.endswith("e") and not word.endswith("ee"):
            return word[:-1]
    if word.endswith("s") and len(word) > 3 and not word.endswith("ss"):
        return word[:-1]
    return word


@lru_cache(maxsize=2048)
def _document_terms(heading, text, focused):
    terms = source_tokens(heading, text)
    return frozenset(_root(t) for t in terms) if focused else frozenset(terms)


def _score_chunk_relevance(question: str, chunk: Dict[str, Any], query_terms=None) -> float:
    """Compute bounded [0, 1] grounding relevance score using whole-token matching."""
    focus = chunk.get("_focus") or chunk.get("_aspect") or question
    if query_terms is None:
        query_terms = {}
    if focus not in query_terms:
        query_terms[focus] = set(tokenize_query(focus))
    q_tokens = query_terms[focus]
    if not q_tokens:
        return 0.0
    if chunk.get("_example"):
        # Dated source comparisons are grounded in metadata as well as prose.
        meta = " ".join(str(chunk.get(k) or "") for k in
                        ("doc_title", "publication_date", "binding_status", "source_type"))
        fields = meta.replace("_", " ").replace("non binding", "non-binding")
        doc_tokens = set(tokenize_query(fields + " " + chunk["_example"]))
        doc_tokens.update(re.findall(r"\b\d{4}\b", fields))
        return round(len(q_tokens & doc_tokens) / len(q_tokens), 4)
    doc_tokens = _document_terms(chunk.get("section_title") or "", chunk.get("text") or "", bool(chunk.get("_focus")))
    if chunk.get("_focus"):
        q_tokens = {_root(t) for t in q_tokens}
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
    import httpx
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


def _lineage(ids, rows, source, target):
    reachable = set(ids)
    while True:
        before = len(reachable)
        reachable.update(target(r) for r in rows if source(r) in reachable)
        if len(reachable) == before:
            return reachable


def _build_supersession_context(retrieved_chunks: List[Dict[str, Any]], as_of=None, history=False, snapshot=None, catalog=None) -> tuple[str, List[SupersessionNote]]:
    doc_ids = list({c.get("document_id") for c in retrieved_chunks if c.get("document_id")})
    if not doc_ids:
        return "No supersession information available.", []

    _, _, incoming = (snapshot or version_snapshot)(as_of)
    if history:
        from app.rag.source_planner import CHANGES
        changes = [r for links in incoming.values() for r in links if r["relationship_type"] in CHANGES]
        doc_ids = _lineage(doc_ids, changes, lambda r: r["source_document_id"], lambda r: r["target_document_id"])
    rels = [r for links in incoming.values() for r in links
            if r["source_document_id"] in doc_ids or r["target_document_id"] in doc_ids]
    if not rels:
        return "No supersession relationships found for retrieved documents.", []

    if catalog is None:
        ids = set(doc_ids) | {r["source_document_id"] for r in rels} | {r["target_document_id"] for r in rels}
        catalog = document_catalog(ids)
    docs_map = {key: d.get("doc_title") or d.get("title", key) for key, d in catalog.items()}

    lines = []
    notes: List[SupersessionNote] = []
    for rel in rels:
        src_title = docs_map.get(rel.get("source_document_id"), rel.get("source_document_id"))
        tgt_title = docs_map.get(rel.get("target_document_id"), rel.get("target_document_id"))
        eff = rel.get("effective_from") or rel.get("effective_date")
        eff_str = eff.strftime("%Y-%m-%d") if isinstance(eff, datetime) else (str(eff)[:10] if eff else "unspecified")
        relation = getattr(rel["relationship_type"], "value", rel["relationship_type"])
        desc = f"{src_title} {relation.lower().replace('_', ' ')} {tgt_title} (effective from {eff_str})"
        meta = rel.get("metadata") or {}
        if meta.get("scope"):
            desc += ". " + meta["scope"]
        lines.append(f"- {desc} [confidence: {rel.get('confidence', 0):.2f}]")
        notes.append(SupersessionNote(
            description=desc,
            references=meta.get("references", []) if meta.get("origin") == "reviewed" else [],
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
    focused: bool = False,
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

    if focused:
        return _focused_extracts(question, ranked_chunks, min_score, supersession_notes)

    # Reserve space for separate sources in comparative questions.
    pool = [(score, c) for score, c in ranked_chunks[:12] if score >= min_score]
    selected = []
    if re.search(r"\b(compare|between|against|align|versus|prevails?|differ|across)\b", question, re.I):
        seen = set()
        for pair in pool:
            key = pair[1]["document_id"]
            if key not in seen:
                selected.append(pair)
                seen.add(key)
            if len(selected) == 2:
                break
    selected.extend(pair for pair in pool if pair not in selected)
    # A named subject may occur below the first four hits. Cover it before
    # filling the remaining slots, preserving comparative source diversity.
    subjects = set(_missing_terms(question, []))
    remaining = subjects.copy()
    chosen = []
    while remaining and len(chosen) < 4:
        def supported(pair):
            return remaining - set(_missing_terms(question, [pair[1]]))
        best = max(selected, key=lambda p: len(supported(p)), default=None)
        if not best or not supported(best):
            break
        remaining -= supported(best)
        chosen.append(best)
        selected.remove(best)
    selected = chosen + selected
    citations = [{
        "chunk_id": chunk["chunk_id"],
        "document_id": chunk["document_id"],
        "exact_snippet": _extract_best_snippet(chunk.get("text", ""), q_tokens, subjects=subjects),
    } for _, chunk in selected[:4]]
    return {"citations": citations, "abstained": not citations}


_TIME_QUESTION = re.compile(
    r"\b(when|time|date|start|day[sz]?|years?|hours?|months?|period|deadline|frequency|often|interval|how long|timeline|duration|effective|periodicity|tenure|retention|how old|age limit|fixed term|delay|how soon|how quickly|how fast)\b", re.I)
_PERIOD = re.compile(
    r"\b(?:[0-9]+|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|sixty|ninety)"
    r"\s+(?:(?:working|business|calendar|banking)\s+)?(?:day|week|month|year|hour)s?\b", re.I)
_DATE = re.compile(r"\b(?:[A-Z][a-z]{2,8}\s+\d{1,2},?\s+(?:19|20)\d\d|\d{4}-\d\d-\d\d)\b")


@lru_cache(maxsize=4096)
def _has_period(text):
    return bool(_PERIOD.search(text))


def _time_bonus(duration, part):
    if duration is None:
        return 0
    if _has_period(part):
        return 5.0 if duration else 1.5
    if _has_date(part):
        return 0.5 if duration else 3.0
    return 0


@lru_cache(maxsize=4096)
def _has_date(part):
    return bool(_DATE.search(part))


def _duration(question):
    return bool(re.search(r"\b(time|deadline|days?|period|how long|interval|hours?|frequency|tenure|retention|duration|age limit|fixed term|delay|how soon|how quickly|how fast)\b", question, re.I))


def _tokens(text):
    return tuple(_root(t) for t in tokenize_query(re.sub(r"[/|]", " ", text)))


@lru_cache(maxsize=1024)
def _passages(text):
    clean = " ".join(text.split())
    parts = re.split(r"(?<!\d\.)(?<!Dy\.)(?<=[.!?])\s+(?=[A-Z(₹➢•])|(?=[➢•])", clean)
    # A reporting instruction may run into a numbered form without a
    # sentence break. Keep the instruction as an independently citable span.
    for item in list(parts):
        form = re.search(r":\s+(?=1[.)]\s+[A-Z])", item)
        if form and form.start() > 40:
            instruction = item[:form.start()+1]
            # Prefer the last numbered section before the form, excluding
            # unrelated prose from the preceding section on the same page.
            sections = re.split(r"(?<=\.)\s+(?=\d+\.\s+[A-Z])", instruction)
            parts.append(sections[-1] if len(sections[-1]) > 40 else instruction)
    return clean, tuple(parts), frozenset(_tokens(text))


@lru_cache(maxsize=4096)
def _passage_terms(text):
    words = _tokens(text)
    return frozenset(words), frozenset(zip(words, words[1:]))


@lru_cache(maxsize=4096)
def _style_adjustment(part):
    """Reusable document-only features for the local extractive ranker."""
    bonus = 0.0
    if re.search(r"\b(shall not|no |must not|do not|means the|at least once|within \w+ working days)\b", part, re.I):
        bonus += 1.25
    if re.search(r"\b(short title|table of contents|shall be called|commencement)\b", part, re.I):
        bonus -= 4
    if re.search(r"\b(shall|must|never|do not|avoid|within|should|prohibited|liable)\b", part, re.I):
        bonus += 0.7
    if len(part) < 30 or re.search(r"\.{4,}|--- \|", part):
        bonus -= 2
    return bonus


_WEB_ADDRESS = re.compile(r"https?://(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:[/?#][^\s)]*)?", re.I)


def _contact_candidates(candidates):
    """Prefer a corroborated address over a stray website or a bare URL scheme."""
    by_address = {}
    found = []
    for item in candidates:
        _, chunk, part, _, _ = item
        links = [m[0].rstrip("/.,;") for m in _WEB_ADDRESS.finditer(part)]
        if not links:
            continue
        for link in links:
            by_address.setdefault(link, set()).add(chunk["document_id"])
        found.append((item, links))
    result = []
    for item, links in found:
        agreement = max(len(by_address[link]) for link in links)
        # Avoid unrelated navigation or a new page heading after the address.
        span = list(_WEB_ADDRESS.finditer(item[2]))[-1]
        tail = item[2][span.end():].strip(".,;) ")
        result.append((item[0] + 4 * (agreement-1) - (8 if tail else 0), *item[1:]))
    return result


def _matching_table_rows(question, ranked, threshold):
    """When a table supplies the requested ranges, keep whole rows and their qualifiers."""
    ranges = _PERIOD.findall(question)
    if len(ranges) < 2:
        return None
    for score, row in ranked[:12]:
        if score < threshold or row.get("chunk_type") != "table":
            continue
        data = row["text"].split("--- | ---\n", 1)
        if len(data) != 2:
            continue
        lines = data[1].splitlines()
        labels = [line.split("|", 1)[0].strip().lower() for line in lines]
        # A repeated leading "within" can be implicit on a later range.
        match = [i for i, label in enumerate(labels) if _has_period(label) and
                 (label in question.lower() or re.sub(r"^within ", "", label) in question.lower())]
        if len(match) >= 2 and len(match) == len(ranges) and match[-1]-match[0]+1 == len(match):
            return {"abstained": False, "citations": [dict(
                document_id=row["document_id"], chunk_id=row["chunk_id"],
                exact_snippet="\n".join(lines[match[0]:match[-1]+1]))]}
    return None


@lru_cache(maxsize=4096)
def _subject_words(part):
    # Source vocabulary only. Keep both singular and literal tokens to match
    # the optional plural suffix used by the subject guard.
    words = set(re.findall(r"\w+", part.lower()))
    return words | {w[:-1] for w in words if w.endswith("s")}


_CLOCK_SOURCE = re.compile(r"\bdate of (?:the )?([a-z]+)\b", re.I)


def _clock_origin(clause, passage):
    """Distinguish the event starting a clock from a later response deadline."""
    origin = _CLOCK_SOURCE.search(clause)
    if not origin:
        return False
    event = origin[1].lower()
    return any(m[1].lower() == event for m in _CLOCK_SOURCE.finditer(passage))


def _focused_extracts(question, ranked, threshold, notes):
    """Select concise extracts and cover requested sources before redundant hits."""
    required = set(_missing_terms(question, []))
    candidates = []
    is_version = VERSION.search(question)
    compound = bool(re.search(r"^(?:can|may|is|are)\b.*\b(?:and|or)\b", question, re.I))
    comparing = COMPARE.search(question)
    disclosure = re.search(r"\b(disclosures?|details|include|contents)\b", question, re.I)
    schedule = disclosure and re.search(r"\bschedule\b", question, re.I)
    financial_comparison = re.search(r"\balign\b", question, re.I) and re.search(r"\binterest\b", question, re.I)
    awareness = comparing and re.search(r"\b(?:awareness|scams?|warnings?)\b", question, re.I)
    # The acronym alone also occurs in age-limit and retention questions.
    verification = comparing and (re.search(r"\b(?:live|video|liveness)\b", question, re.I)
                                  or (awareness and re.search(r"\bv-cip\b", question, re.I)))
    governance = bool(re.search(r"\b(governance|oversight|controls)\b", question, re.I)) and not re.search(r"\b(?:list|criteria|elements|include|contents)\b", question, re.I)
    role_query = bool(re.search(r"\b(role|responsibilities|duties)\b", question, re.I))
    if re.search(r"\btable\b", question, re.I) and not any(c.get("_focus") for _, c in ranked[:12]):
        table = _matching_table_rows(question, ranked, threshold)
        if table:
            return table
    contacts = bool(re.search(r"\b(url|portal|website)\b", question, re.I))

    modal = re.search(r"\b(mandatory|compulsory|required|necessary|permitted|prohibited|allowed)\b", question, re.I)
    clauses, focuses = {}, {}
    subjects = required.copy()
    # Only passage hits need document frequencies. Avoid constructing a
    # vocabulary-wide Counter for every source clause.
    vocabulary = [_passages(c["text"])[2] for _, c in ranked[:12]]
    frequency = {}
    for score, chunk in ranked[:12]:
        if score < threshold:
            continue
        focus = chunk.get("_focus") or chunk.get("_aspect") or question
        clause = chunk.get("_clause") or question
        if clause not in clauses:
            limit = re.search(r"\b(maximum|limit|age|delay|threshold)\b", clause, re.I)
            retain = re.search(r"\b(retention|retain|keep|preserv\w*|tenure|minimum)\b", clause, re.I)
            exclude_deadline = re.search(r"\b(retention|keep|tenure|minimum|age limit|delay)\b", clause, re.I)
            timed = _TIME_QUESTION.search(clause)
            duration = _duration(clause) if timed else None
            clauses[clause] = limit, retain, exclude_deadline, timed, duration
        limit, retain, exclude_deadline, timed, duration = clauses[clause]
        if focus not in focuses:
            focuses[focus] = _tokens(" ".join(topics(focus) or tokenize_query(focus)))
        words = focuses[focus]
        if not chunk.get("_focus") and not chunk.get("_aspect"):
            title = set(_tokens(chunk.get("doc_title") or chunk.get("document_title") or ""))
            specific = [w for w in words if w not in title]
            if len(specific) >= 2:
                words = specific
        wanted = set(words)
        wanted.update(re.findall(r"\b\d{1,3}\b", focus) if re.search(r"\b\d{1,3}\b", question) else [])
        pairs = set(zip(words, words[1:]))
        clean, original, _ = _passages(chunk["text"])
        segments = list(original)
        if verification:
            # The video-quality rule and anti-spoofing control may be consecutive
            # list items. Preserve both when they occur together on the same page.
            for a, b in zip(original, original[1:]):
                if "live video" in a.lower() and "liveness" in b.lower() and a+" "+b in clean and len(a+b)<420:
                    segments.append(a+" "+b)
        if contacts:
            for url in _WEB_ADDRESS.finditer(clean):
                # Preserve the label immediately preceding a printed link.
                label = re.split(r"[.;:]\s+|\b(?:the|of)\s+(?=[A-Z])", clean[:url.start()])[-1]
                start = url.start()-len(label) if len(label) <= 120 else url.start()
                part = clean[start:url.end()].strip()
                if part.count("(") > part.count(")") and clean[url.end():url.end()+1] == ")":
                    part += ")"
                segments.append(part)
        # An initial filing and a later amendment can have different clocks.
        # Prefer a nearby deadline for the action in the source-specific clause.
        filing = timed and re.search(r"\b(upload|submit|file|register|report)(?:ing|ed|s)?\b", clause, re.I)
        role = not timed and role_query
        if role:
            for item in original:
                # The first duty often precedes an enumerated list of deadlines.
                duty = re.split(r";\s+(?=[a-z]\))", item, maxsplit=1)
                if len(duty) == 2 and re.search(r"\b(shall|must)\b", duty[0], re.I):
                    segments.append(duty[0]+";")
        # Keep complementary prohibitions together for a compound yes/no question.
        if not timed and compound and chunk.get("document_status") != "SUPERSEDED":
            for a, b in zip(original, original[1:]):
                if len(a)+len(b) < 500 and re.search(r"\b(?:no|not)\b", b, re.I):
                    if (_passage_terms(b)[0] & wanted) - _passage_terms(a)[0] and a+" "+b in clean:
                        segments.append(a+" "+b)
        # An enumerated policy list often follows the complete approval requirement.
        # Retain the latter when the question asks about oversight rather than list contents.
        if governance:
            for sentence in original:
                for provision in re.split(r"(?<=\.)\s+(?=\d+\. [A-Z])", sentence):
                    provision = re.sub(r"^.*?\b\d+\.\s+(?=A bank\b)", "", provision)
                    head = re.split(r",\s+which shall (?:include|incorporate)\b", provision, maxsplit=1)[0]
                    if "shall" in head and 45 < len(head) < len(sentence):
                        segments.append(head)
        # Join a short continuation carrying a duration, condition or exception
        # only when both sentences occur consecutively in the same source.
        if timed:
            for a, b in zip(original, original[1:]):
                if len(a) + len(b) < 410 and _time_bonus(duration, b) and not _time_bonus(duration, a):
                    if _passage_terms(a)[0] & wanted and a+" "+b in clean:
                        segments.append(a+" "+b)
        # Enumerated obligations can span an entire page. Score each intact
        # item separately, retaining the original text for citation locking.
        for segment in list(segments):
            if len(segment) > 370:
                items = re.split(r"(?<=;)\s+(?=\(\d+[A-Za-z]?\))", segment)
                if len(items) > 1:
                    segments.extend(items)
        for part in segments:
            if not part or (len(part) < 22 and len(clean) > 22 and not (contacts and _WEB_ADDRESS.search(part))):
                continue
            table_fact = False
            if len(part) > 480 and "Table " in part and " | " not in part and not timed:
                # Prefer a complete range and outcome over an incomplete table window.
                first = re.search(r"\bWithin [\w -]+? days? [A-Z][^.;]+?(?= Within | Beyond )", part)
                if first and len(first[0]) < 150 and _passage_terms(first[0])[0] & wanted:
                    # Keep the applicability condition in the same locked
                    # excerpt. A threshold alone may not describe all cases.
                    start = re.split(r"(?<=\.)\s+(?=\d+\.\s+[A-Z])", part[:first.start()])[-1]
                    part = start + first[0]
                    table_fact = True
            if len(part) > 480 and not table_fact:
                # Keep the whole sentence when a short window could remove a condition.
                if len(part) > 850 or not timed:
                    part = _extract_best_snippet(part, sorted(wanted), 460, required)
            terms, consecutive = _passage_terms(part)
            hits = terms & wanted
            named = subjects.intersection(_subject_words(part)) if subjects else set()
            is_url = contacts and _WEB_ADDRESS.search(part)
            if not hits and not named and not is_url:
                continue
            bigrams = len(pairs.intersection(consecutive))
            for t in hits:
                if t not in frequency:
                    frequency[t] = sum(t in terms for terms in vocabulary)
            merit = sum(1.1 + 2.5 / max(1, frequency[t]) for t in hits) + 1.2*bigrams + score + len(named)
            if chunk.get("_focus"):
                merit += 1.2
                # Distinguish a narrow subject from broad shared vocabulary.
                if len(wanted) >= 3 and len(hits) >= 2:
                    merit += .35 * bigrams + 1.5 * len(hits) / len(wanted)
                if limit and _has_period(part):
                    if re.search(r"\b(more than|not exceeding|exceed|older than|maximum|not later)\b", part, re.I):
                        merit += 3
            if table_fact:
                merit += 12
            if governance:
                if "shall" in part and len(part) < 265 and hits and re.search(r"\b(?:monitor|control|approved|responsibility)\b", part, re.I):
                    merit += 14
            if role and re.search(r"\b(shall|must)\b", part, re.I):
                if re.search(r"\b(review|escalated|investigate|resolve|decide)\b", part, re.I):
                    merit += 4
                if re.search(r"\b(?:referred|escalated|sent)\b.*\bfor (?:review|decision|resolution)\b", part, re.I):
                    merit += 6
            if hits:
                temporal = _time_bonus(duration, part)
                if filing and len(hits) >= 2 and _has_period(part):
                    action = re.search(r"\b" + filing[1] + r"(?:ing|ed|s)?\b[^.;]{0,65}\bwithin\b", part, re.I)
                    if action:
                        merit += 5
                # A generic time unit or record reference alone cannot justify
                # a strong deadline boost for a detailed multi-term request.
                merit += temporal if len(hits) >= 2 or len(wanted) < 3 else temporal * .25
                if timed and "date of" in clause.lower() and _has_period(part) and _clock_origin(clause, part):
                    merit += 7
                if retain:
                    if re.search(r"\b(at least|not less than|maintain|retain\w*|preserv\w*|tenure)\b", part, re.I):
                        merit += 2.5 if _has_period(part) else 0
                if timed and len(hits) >= 2 and not exclude_deadline and _has_period(part) and re.search(r"\bwithin\s+", part, re.I):
                    merit += 3.2
            if modal:
                if re.search(r"\b(not|never|only|unless|prohibited|compulsory|mandatory)\b", part, re.I):
                    merit += 1.5
            if is_version and timed and re.search(r"\beffective date\b", question, re.I):
                # Reviewed source-clause numbers disambiguate unrelated uses
                # of the same terms within a consolidated publication.
                numbers = re.findall(r"\b\d{1,3}\b", focus)
                if any(re.search(r"\b"+n+r"\.", part) for n in numbers) and _DATE.search(part):
                    merit += 8
            if is_version and timed and re.search(r"\b\d{1,2},? \d{4}\b", part):
                merit += 1.5
            if not chunk.get("_focus") and len(hits) < 2 and not named and not is_url:
                merit -= 1.5
            if len(part) > 330 and not (timed and len(_PERIOD.findall(part)) >= 2):
                merit -= 0.65 + max(0, len(part)-460) / 110
            if contacts and is_url and len(part) <= 130:
                merit += 6
            if re.search(r"https?://", part) and re.search(r"\b(url|portal|link|website)\b", question, re.I):
                merit += 5
            if chunk.get("document_status") == "SUPERSEDED" and not is_version and not comparing:
                merit -= 2
            # Give direct obligations priority over worked examples and headings.
            if schedule and re.search(r"\bshall (?:also )?include\b", part, re.I) and "schedule" in part.lower() and len(hits) >= 2:
                merit += 21
            if financial_comparison and re.search(r"\b(?:shall not capitali[sz]e|no capitali[sz]ation)\b", part, re.I) and "interest" in part:
                merit += 14
            if verification and "live video" in part.lower() and len(hits) >= 2 and "shall" in part:
                merit += 10
            if verification and re.search(r"\b(liveness|spoof detection)\b", part, re.I) and "shall" in part:
                merit += 15
            if awareness and chunk.get("binding_status") == "non_binding_guidance":
                # Prefer a concrete attack mechanism and preventive action to general advice.
                if re.search(r"\b(?:never|do not|avoid)\b", part, re.I):
                    if re.search(r"\b(?:otp|phishing|qr code|unsolicited|suspicious links?)\b", part, re.I):
                        merit += 8
                    if "kyc" in question.lower() and "kyc" in part.lower():
                        merit += 12
                    if "kyc" in part.lower() and re.search(r"\b(?:links?|sms|messages?)\b", part, re.I):
                        merit += 16 if "kyc" in question.lower() else 0
                if re.search(r"\b(?:do not|never|avoid|beware)\b", part, re.I) and hits:
                    merit += 5
                if re.search(r"\b(intended to|purpose of this|foreword)\b", part, re.I):
                    merit -= 9
            merit += _style_adjustment(part)
            # Prefer continuous prose when PDF table extraction duplicates a provision.
            if re.search(r"\|\s*\|", part) or (" | " in part and not re.search(r"\btable\b", clause, re.I)):
                merit -= 5
            candidates.append((merit, chunk, part, hits, named))
    selected, used, covered = [], set(), set()
    targets = {c["document_id"] for _, c in ranked[:12] if c.get("_focus")}
    if targets and (len(targets) > 1 or VERSION.search(question) or not COMPARE.search(question)):
        candidates = [x for x in candidates if x[1].get("_focus")]
    if contacts and (len(targets) <= 1 or re.match(r"cite\b", question, re.I)):
        urls = _contact_candidates(candidates)
        if urls:
            candidates = urls
            targets = {x[1]["document_id"] for x in urls}
        elif re.search(r"\bURL\b", question, re.I) and not re.search(r"\b(helpline|phone|email)\b", question, re.I):
            return {"abstained": True, "citations": []}
    if not targets and not COMPARE.search(question):
        # Preserve relevant evidence on both sides of an included historical change.
        backed = {c["document_status"] for _, c in ranked[:12] if c.get("document_status")}
        if "SUPERSEDED" in backed:
            for note in notes:
                ends = {note.source_document_id, note.target_document_id}
                good = {x[1]["document_id"] for x in candidates if len(x[3]) >= 2}
                if ends <= good:
                    targets.update(ends)
                    break
    # Schedules often sit next to a distinct applicability clause. Cite both,
    # even when the clauses occur in the same PDF chunk.
    if schedule and not targets and not comparing:
        duties = [x for x in candidates if "schedule" in x[2].lower()
                  and re.search(r"\bshall (?:also )?include\b", x[2], re.I) and len(x[3]) >= 2]
        if duties:
            duty = max(duties, key=lambda x: x[0])
            scopes = [x for x in candidates if x[1]["document_id"] == duty[1]["document_id"]
                      and "applicable" in x[2] and "on or after" in x[2] and len(x[3]) >= 3]
            if scopes:
                scope = max(scopes, key=lambda x: x[0])
                if scope[2] != duty[2] and (scope[4] | duty[4]) >= required:
                    return {"abstained": False, "citations": [
                        dict(document_id=c["document_id"], chunk_id=c["chunk_id"],
                             exact_snippet=re.sub(r"^\(\d+\)(?=The )", "", part))
                        for _, c, part, _, _ in [duty, scope]]}
    while candidates and len(selected) < 4:
        def priority(item):
            merit, c, part, hits, named = item
            new = c["document_id"] not in used
            if compound and selected and new and c.get("document_status") == "SUPERSEDED":
                # Prefer a short corroborating provision over duplicating a full
                # current paragraph already quoted for a compound question.
                if len(hits) >= 2 and part.rstrip(".") in selected[0]["exact_snippet"]:
                    merit += max(0, 6 - len(part)/35)
            return (new and c["document_id"] in targets,
                    merit + len(hits-covered) + 0.6*new + len(named & required))
        best = max(candidates, key=priority)
        merit, chunk, part, hits, named = best
        if selected and (re.match(r"cite\b", question, re.I) or (role_query and not COMPARE.search(question) and not required)) and not priority(best)[0]:
            break
        need_more = (priority(best)[0] or required & named or len(hits-covered) >= 2
                     or (len(selected) == 1 and (COMPARE.search(question) or hits-covered)))
        if selected and len(targets) > 1 and targets <= used and not (required & named):
            break
        if selected and not need_more:
            break
        if compound and selected and chunk.get("document_status") == "SUPERSEDED":
            # Prefer an exact, shorter historical corroboration when a longer
            # obligation was already cited from the current source.
            prior = " ".join(selected[0]["exact_snippet"].split())
            choices = [x for x in candidates if x[1]["document_id"] == chunk["document_id"]
                       and len(x[3]) >= 2 and re.search(r"\b(no|not)\b", x[2], re.I)
                       and re.sub(r"[,.;]", "", x[2]) in re.sub(r"[,.;]", "", prior)]
            if choices:
                merit, chunk, part, hits, named = min(choices, key=lambda x: len(x[2]))
        if is_version and re.search(r"\beffective date\b", question, re.I) and chunk.get("document_status") == "SUPERSEDED":
            # Keep an explicit, self-contained commencement sentence, not
            # unrelated obligations joined by the general timeline heuristic.
            for sentence in re.split(r"(?<=[.?!])\s+(?=[A-Z])", part):
                if _DATE.search(sentence) and re.search(r"\b(?:come into effect|take effect|effective from)\b", sentence, re.I):
                    part = sentence
                    break
        if governance and "which shall" in part:
            # Cite the approval duty as a complete clause for a governance
            # overview. Detailed list questions retain the full provision.
            match = re.search(r"\b(A bank [^.;]+?shall [^.;]+?approved by [^,.;]+), which shall", part)
            if match and not re.search(r"\b(?:list|criteria|elements|include|contents)\b", question, re.I):
                part = match[1]
        selected.append(dict(chunk_id=chunk["chunk_id"], document_id=chunk["document_id"], exact_snippet=part))
        covered.update(hits)
        required.difference_update(named)
        used.add(chunk["document_id"])
        if not targets and not COMPARE.search(question) and not required and not chunk.get("_aspect"):
            candidates = [x for x in candidates if x[1]["document_id"] in used]
        candidates = [x for x in candidates if (x[2] != part or x[1]["document_id"] != chunk["document_id"]) and
                      x[1]["chunk_id"] != chunk["chunk_id"]]
    return {"citations": selected, "abstained": not selected}


def _missing_terms(question, chunks):
    """A generic word match cannot substitute for the named subject of a question."""
    terms = set(re.findall(r"\b[A-Z]{3,}s?\b", question))
    if "URL" in terms and any(_WEB_ADDRESS.search(c.get("text", "")) for c in chunks):
        terms.discard("URL")
    if not terms or question.isupper():
        return []
    terms = {t.rstrip("s").lower() for t in terms} - {"the", "and", "for", "not", "how", "what"}
    evidence = " ".join(
        f"{c.get('doc_title') or c.get('document_title', '')} {c.get('section_title', '')} {c.get('text', '')}"
        for c in chunks
    ).lower()
    return sorted(t for t in terms if not re.search(r"\b" + re.escape(t) + r"s?\b", evidence))


@lru_cache(maxsize=1024)
def _quote_pattern(quote):
    """Compile only the whitespace-flexible, word-bounded literal, never an answer."""
    pattern = r"\s+".join(re.escape(word) for word in quote.split())
    if quote[0].isalnum():
        pattern = r"(?<!\w)" + pattern
    if quote[-1].isalnum():
        pattern += r"(?!\w)"
    return re.compile(pattern)


def _lock_citations(
    raw_citations: List[Dict[str, Any]],
    retrieved_chunks: List[Dict[str, Any]],
    question: str,
) -> List[Citation]:
    """Validate and enrich LLM citations strictly against retrieved chunks."""
    by_chunk = {c["chunk_id"]: c for c in retrieved_chunks}
    locked = []
    seen = set()
    for raw in raw_citations:
        if not isinstance(raw, dict) or not isinstance(raw.get("chunk_id"), str):
            continue
        chunk = by_chunk.get(raw["chunk_id"])
        if not chunk or raw.get("document_id") != chunk["document_id"]:
            continue
        quote = raw.get("exact_snippet") or raw.get("text_excerpt")
        if not isinstance(quote, str) or not quote.strip() or len(quote) > len(chunk["text"]):
            continue
        # Match the complete, case-sensitive span. Return the original whitespace.
        match = _quote_pattern(quote.strip()).search(chunk["text"])
        if not match or (chunk["chunk_id"], match.span()) in seen:
            continue
        seen.add((chunk["chunk_id"], match.span()))
        verbatim = match.group()
        doc_title = chunk.get("doc_title") or chunk.get("document_title") or ""
        page = chunk.get("page_start") or chunk.get("page_number")
        section = chunk.get("section_heading") or chunk.get("section_number") or ""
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
            clause=chunk.get("section_number") or section,
            page=page,
            chunk_id=chunk.get("chunk_id"),
            effective_date=chunk.get("document_effective_date") or chunk.get("effective_date"),
            document_status=chunk.get("document_status"),
            claim_supported=verbatim,
            text_excerpt=verbatim,
            exact_snippet=verbatim,
            confidence=score,
        ))
    return locked


class AnswerGenerator:
    """Main citation-locked RAG answer generator."""

    def __init__(self, embedding_provider=None, *, baseline=False):
        self.baseline = baseline
        self.embedding_provider = embedding_provider
        self.settings = get_settings()

    def answer(self, request: AskRequest) -> AskResponse:
        start_time = time.time()
        min_score = self.settings.citation_min_score

        decomposed = decompose_query(request.question)
        if not request.use_cross_document_reasoning:
            decomposed.subqueries = [SubQuery(query=request.question)]
        base_filters = dict(request.filters or {})
        if request.as_of:
            base_filters["as_of"] = request.as_of
        if "year" in base_filters:
            base_filters.setdefault("as_of", f"{int(base_filters['year']):04d}-12-31")
        # Only infer a cutoff from explicit temporal language, never from a circular ID.
        when = re.search(r"\b(?:as of|as at|in the year|during|in)\s+((?:19|20)\d{2})(?:-(\d{2})-(\d{2}))?\b(?![-/])", request.question, re.I)
        if when and decomposed.reasoning_type != "temporal_comparison":
            base_filters.setdefault("as_of", f"{when[1]}-{when[2] or '12'}-{when[3] or '31'}")
        cutoff = base_filters.get("as_of")
        if cutoff:
            try:
                utc_day(cutoff)
            except ValueError:
                return AskResponse(question=request.question, answer="Invalid historical date.",
                                   abstained=True, abstention_reason="Use a valid date in YYYY-MM-DD format.",
                                   status=AnswerStatus.INSUFFICIENT_EVIDENCE, generation_mode="abstained")
        if cutoff and len(decomposed.subqueries) > 1:
            decomposed.subqueries = [SubQuery(query=request.question)]
        if request.document_id:
            base_filters["document_id"] = request.document_id

        # One consistent view per date within this answer only. The next
        # request always observes new uploads and relationship edits.
        # One projected read supplies source labels, eligibility and index revisions.
        # Keep internal fields separate from any public response or prompt.
        records = document_catalog(with_versions=True) if not self.baseline else None
        internal = {"base_status", "index_pending", "supersedes_document_id", "search_revision", "updated_at", "_id"}
        catalog = None if records is None else {
            did: {k: v for k, v in row.items() if k not in internal}
            for did, row in records.items()
        }

        @lru_cache(maxsize=8)
        def snapshot(day=None):
            return version_snapshot(day, documents=records)

        @lru_cache(maxsize=1)
        def index_provider():
            return current_index(None if records is None else records.values())
        all_chunks: List[Dict[str, Any]] = []
        seen_chunk_ids = set()

        # Extra unfiltered searches would leak later rules into past comparisons.
        decomposed.subqueries = [q for q in decomposed.subqueries if q.purpose != "comparison"]
        examples = None
        if not self.baseline and request.use_cross_document_reasoning:
            examples = authority_examples(request.question, base_filters, snapshot, index_provider, catalog)
        plans = []
        # Independent contact lookups in explicitly named publications do not
        # require version traversal or a cross-document inference.
        contact_lookup = bool(re.search(r"\b(url|portal|website)\b", request.question, re.I))
        if (examples is None and not self.baseline and (request.use_cross_document_reasoning or contact_lookup)
                and decomposed.reasoning_type != "temporal_comparison"):
            plans = source_plan(request.question, base_filters, request.include_superseded, snapshot=snapshot, catalog=catalog)
            if not request.use_cross_document_reasoning:
                plans = [q for q in plans if not q.requires_supersession_check]
            decomposed.subqueries.extend(plans)
        targets = {q.filters["document_id"] for q in plans}
        if not self.baseline and not plans and decomposed.reasoning_type != "temporal_comparison":
            # Separate coordinated topics can land on distant pages of the same source.
            parts = re.split(r"\band\b", request.question, flags=re.I)
            if len(parts) == 2 and all(len(topics(t)) >= 2 for t in parts) and re.search(r"\([A-Z-]{2,}s?\)", request.question):
                for part in parts:
                    query = " ".join(t[:-1] if t.endswith("s") and len(t)>3 else t for t in topics(part))
                    decomposed.subqueries.append(SubQuery(query=query, purpose="aspect"))
        if examples is not None:
            decomposed.subqueries = [SubQuery(query=request.question)]
            targets = {c["document_id"] for c in examples}
        by_id = {}
        for sub_index, subq in enumerate(decomposed.subqueries):
            query_embedding = []
            if examples is None and self.embedding_provider:
                try:
                    query_embedding = self.embedding_provider.embed_query(subq.query)
                except Exception as e:
                    logger.warning(f"Embedding failed for sub-query: {e}")

            merged_filters = dict(base_filters)
            for k, v in (subq.filters or {}).items():
                if k not in merged_filters:
                    merged_filters[k] = v

            if examples is not None:
                results = examples
            elif self.baseline:
                from app.retrieval.vector_search import vector_search
                from app.retrieval.hybrid_retriever import _enrich_with_document_info
                results = _enrich_with_document_info(vector_search(
                    query_embedding, top_k=request.top_k, include_superseded=True,
                    chunking_strategy="naive",
                ))
            else:
                results = hybrid_retrieve(
                    answer_only=True, snapshot=snapshot, index_provider=index_provider, catalog=catalog, query=subq.query, query_embedding=query_embedding,
                    top_k=max(request.top_k, 28 if subq.requires_supersession_check else 18) if subq.purpose == "source" else request.top_k, filters=merged_filters,
                    include_superseded=request.include_superseded and "year" not in subq.filters,
                )

            for chunk in results:
                if str(chunk.get("chunk_type", "")).lower() == "reference":
                    continue  # Generated cross-reference lists are not verbatim source text.
                if chunk["chunk_id"] not in seen_chunk_ids:
                    by_id[chunk["chunk_id"]] = chunk
                    seen_chunk_ids.add(chunk["chunk_id"])
                    all_chunks.append(chunk)
                if subq.purpose == "aspect":
                    by_id[chunk["chunk_id"]]["_aspect"] = subq.query
                if subq.purpose == "source":
                    hit = by_id[chunk["chunk_id"]]
                    hit["_focus"] = subq.query
                    hit["_clause"] = subq.source_clause
                    hit["token_coverage"] = chunk.get("token_coverage", 0)
                    hit["vector_score"] = chunk.get("vector_score", 0)
                by_id[chunk["chunk_id"]].setdefault("subquery_indices", []).append(sub_index)

        if not all_chunks:
            elapsed = (time.time() - start_time) * 1000
            self._log_query(request.question, [], "No matching chunks", [], 0.0, True, elapsed)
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
        query_terms = {}
        ranked_chunks = sorted(
            [(_score_chunk_relevance(request.question, c, query_terms), c) for c in all_chunks],
            key=lambda x: x[0],
            reverse=True,
        )
        if targets and VERSION.search(request.question):
            # Only the eligible side of a named version comparison may be quoted.
            ranked_chunks = [(s, c) for s, c in ranked_chunks if c["document_id"] in targets]
            if not ranked_chunks:
                return AskResponse(question=request.question, status=AnswerStatus.INSUFFICIENT_EVIDENCE,
                                   abstained=True, answer="No passages match the requested version and filters.",
                                   generation_mode="abstained")
        if targets:
            if _TIME_QUESTION.search(request.question):
                # Rank duration-bearing candidates before truncating the evidence pool.
                # This changes order only. It cannot lift a weak hit past min_score.
                def timing_priority(pair):
                    score, row = pair
                    if (score >= min_score and row.get("_focus") and _has_period(row["text"])
                            and _TIME_QUESTION.search(row.get("_clause") or request.question)):
                        clause = row.get("_clause") or request.question
                        if "date of" in clause.lower() and _clock_origin(clause, row["text"]):
                            return score + 0.46
                        return score + 0.23
                    return score
                ranked_chunks.sort(key=timing_priority, reverse=True)
            ranked_chunks = diversify(ranked_chunks, min_score, targets)
        top_score = max(s for s, _ in ranked_chunks)
        ordered_chunks = [c for _, c in ranked_chunks]

        # Build supersession context
        report_day = cutoff or max((c["as_of"] for c in ordered_chunks if c.get("as_of")), default=None)
        supersession_context, db_sup_notes = (
            ("", []) if self.baseline else _build_supersession_context(ordered_chunks, report_day, bool(VERSION.search(request.question)), snapshot=snapshot, catalog=catalog)
        )

        # Detect guidance vs. binding-rule mix warning
        binding_present = any(c.get("binding_status") == "binding" for c in ordered_chunks[:6])
        guidance_present = any(c.get("binding_status") == "non_binding_guidance" for c in ordered_chunks[:6])
        drift_warnings: List[str] = []
        if binding_present and guidance_present:
            drift_warnings.append(
                "Results include guidance and binding sources. Check the type, dates and scope of each source."
            )
        if any(c.get("document_status") in ("SUPERSEDED", "AMENDED", "PARTIALLY_SUPERSEDED") for c in ordered_chunks[:6]):
            drift_warnings.append(
                "One or more retrieved sources are marked SUPERSEDED or AMENDED. Check the supersession notes before relying on them."
            )

        # Hard low-confidence abstention gate
        subject = request.question if self.baseline else re.sub(
            r"\b[A-Z]+\([A-Z]+\)[A-Z]+\b", lambda m: m.group().lower(), request.question)
        missing = _missing_terms(subject, ordered_chunks[:12])
        # A matching acronym alone cannot establish applicability to a named location.
        if not self.baseline:
            places = re.findall(r"\b(?:in|from|within)\s+([A-Z][a-z]{2,}(?: [A-Z][a-z]+)*)(?=[?.!]|$)", subject)
            for place in places:
                if not any(place.lower() in " ".join(str(c.get(k) or "") for k in
                           ("text", "doc_title", "document_title", "section_title")).lower()
                           for c in ordered_chunks[:12]):
                    missing.append(place)
        ambiguous = not self.baseline and not targets and ambiguous_source(
            request.question, base_filters, request.include_superseded, snapshot=snapshot)
        if top_score < min_score or missing or ambiguous:
            elapsed = (time.time() - start_time) * 1000
            self._log_query(request.question, ordered_chunks, "Insufficient evidence", [], top_score, True, elapsed)
            return AskResponse(
                question=request.question,
                answer=("Several documents match that year and type. Please specify the document title or identifier."
                        if ambiguous else "Insufficient evidence in the indexed documents to answer reliably."),
                status=AnswerStatus.INSUFFICIENT_EVIDENCE,
                confidence=round(top_score, 3),
                abstained=True,
                abstention_reason=(
                    "Ambiguous document description." if ambiguous else "No supporting passage for " + ", ".join(missing).upper() + "."
                    if missing else f"Best evidence match {top_score:.2f} is below {min_score:.2f}."
                ),
                document_id_filter=request.document_id,
                drift_warnings=drift_warnings,
                citations=[],
                evidence=[self._format_evidence_item(sc, c) for sc, c in ranked_chunks[:6]],
                related_documents=self._get_related_docs(ordered_chunks, catalog),
                supersession_notes=[],
                latency_ms=elapsed,
                retrieved_chunk_ids=list(seen_chunk_ids),
                generation_mode="abstained",
            )

        # Call configured LLM or local citation-locked extractive synthesizer
        local = (self.settings.llm_provider or "local_extractive").strip().lower() == "local_extractive"
        evidence_text = "" if local or examples or self.baseline else _format_evidence(ordered_chunks[:12])
        if examples:
            raw_response = {"citations": [dict(chunk_id=c["chunk_id"], document_id=c["document_id"],
                                               exact_snippet=c["_example"]) for c in examples]}
            gen_mode = "local_extractive"
        elif self.baseline:
            raw_response = _local_extractive_answer(request.question, ranked_chunks, [], min_score)
            gen_mode = "naive_extractive"
        else:
            raw_response, gen_mode = self._call_llm(
                request.question, evidence_text, supersession_context, ranked_chunks, db_sup_notes, min_score
            )
        parsed = raw_response if isinstance(raw_response, dict) else _parse_llm_response(raw_response)

        # The model can select evidence. Only validated source text reaches the reader.
        if not isinstance(parsed, dict):
            parsed = {}
        raw = parsed.get("citations")
        pool = ordered_chunks[:12]
        citations = _lock_citations(raw[:12], pool, request.question) if isinstance(raw, list) else []
        citations = [c for c in citations if c.confidence >= min_score]
        abstained = parsed.get("abstained") is True
        if not examples and not abstained and (not citations or len(citations) != len(raw or [])):
            replacement = _local_extractive_answer(request.question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline)
            citations = [c for c in _lock_citations(replacement["citations"], pool, request.question)
                         if c.confidence >= min_score]
            if not gen_mode.startswith("local"):
                gen_mode = "local_extractive_fallback"
        cited_chunks = [by_id[c.chunk_id] for c in citations]
        if abstained or not citations or (examples and len(citations) != len(examples)) or _missing_terms(subject, cited_chunks):
            abstained, citations = True, []
            status = AnswerStatus.INSUFFICIENT_EVIDENCE
            parsed = {"answer": "Insufficient evidence for a verified quotation.",
                      "abstention_reason": "No supported answer selected."}
        else:
            historic = any(c.document_status in ("SUPERSEDED", "HISTORICAL") for c in citations)
            if historic or any(c.get("as_of") and utc_day(c["as_of"]) < utc_day() for c in cited_chunks):
                status = AnswerStatus.HISTORICAL
            elif report_day and utc_day(report_day) > utc_day():
                status = AnswerStatus.REVIEW_REQUIRED
            elif any(c.document_status in ("AMENDED", "PARTIALLY_SUPERSEDED", "UNKNOWN") for c in citations):
                status = AnswerStatus.REVIEW_REQUIRED
            elif all(c.binding_status == "non_binding_guidance" for c in citations):
                status = AnswerStatus.GUIDANCE
            elif len({c.binding_status for c in citations}) > 1:
                status = AnswerStatus.REVIEW_REQUIRED
            else:
                status = AnswerStatus.CURRENT
            lines = []
            cited_ids = {c.document_id for c in citations}
            if examples:
                lines.append("Where both apply, the binding requirement governs. Non-binding guidance cannot override it.")
                lines.append("These passages illustrate the difference in wording. They do not establish a conflict or a change of version.")
                if examples[0]["_ambiguous"]:
                    lines.append("Multiple documents match the year and type. Specify the title and activity for a specific ruling.")
                status = AnswerStatus.REVIEW_REQUIRED
            elif not self.baseline and VERSION.search(request.question):
                direct = [n for n in db_sup_notes if n.source_document_id
                          and n.relationship_type in ("SUPERSEDES", "CONSOLIDATES", "REPLACES", "AMENDS", "PARTIALLY_AMENDS")]
                ancestors = _lineage(cited_ids, direct, lambda n: n.source_document_id, lambda n: n.target_document_id)
                direct = [n for n in direct if n.source_document_id in ancestors]
                if direct:
                    lines.extend(n.description for n in direct)
                    if any(c.document_status == "SUPERSEDED" for c in citations) or any(n.references for n in direct):
                        status = AnswerStatus.REVIEW_REQUIRED
                else:
                    lines.append("No effective version link verified. These excerpts alone cannot establish precedence.")
                    status = AnswerStatus.REVIEW_REQUIRED
            if targets - cited_ids and len(targets) > 1:
                lines.append("Partial comparison. A requested source lacks a supporting passage.")
                status = AnswerStatus.REVIEW_REQUIRED
            if not examples and len({c.binding_status for c in citations}) > 1:
                lines.append("The guidance provides context. Check the binding passage for applicable requirements.")
            if not self.baseline:
                if cutoff:
                    lines.insert(0, f"As of {cutoff}")
                if (gen_mode == "local_extractive" and not examples and not base_filters
                        and not historic and not VERSION.search(request.question)
                        and not any(c.get("as_of") for c in cited_chunks)
                        and re.search(r"\b(scams?|warnings?|governance|oversight|controls|align|outlook|disclosure|liability|complaints|fraud awareness)\b", request.question, re.I)):
                    # Enrich only after the primary evidence has passed the ordinary
                    # relevance, scope and abstention gates.
                    for row, quote in additional_evidence(request.question, tuple(citations), index_provider, catalog):
                        extra = _lock_citations([dict(chunk_id=row["chunk_id"], document_id=row["document_id"],
                                                      exact_snippet=quote)], [row], request.question)
                        if not extra or extra[0].confidence < min_score:
                            continue
                        if len(citations) >= 10:
                            break
                        citations.extend(extra)
                        if not any(c["chunk_id"] == row["chunk_id"] for c in ordered_chunks[:10]):
                            ranked_chunks[:] = [(s, c) for s, c in ranked_chunks if c["chunk_id"] != row["chunk_id"]]
                            ranked_chunks.insert(len(citations) - 1, (extra[0].confidence, row))
                            ordered_chunks = [c for _, c in ranked_chunks]
                locked = [(c.model_copy(), c.text_excerpt) for c in citations]
                if examples and not cutoff:
                    parsed = {"answer": authority_summary(citations, examples[0]["_ambiguous"])}
                else:
                    parsed = {"answer": synthesize(request.question, citations, lines)}
                if gen_mode == "local_extractive" and not cutoff and not examples and VERSION.search(request.question):
                    from app.rag.synthesis import focus_commencement
                    focus_commencement(request.question, citations)
                if gen_mode == "local_extractive" and not cutoff and not examples and not VERSION.search(request.question):
                    details = definition_schedule(request.question, citations) if not lines else None
                    if details:
                        parsed["answer"], citations = details
                    else:
                        focus_quotes(request.question, citations)
                if not verified(parsed["answer"], citations, locked, lines):
                    parsed["answer"], citations = restore(locked, lines)
                    status = AnswerStatus.REVIEW_REQUIRED
            else:
                for i, c in enumerate(citations, 1):
                    day = by_id[c.chunk_id].get("as_of")
                    label = f"as of {day}, " if day else ""
                    lines.append(f"[E{i}] {c.title} ({label}{c.document_status}, {c.binding_status}, "
                                 f"p. {c.page or '?'}) — {c.exact_snippet}")
                parsed = {"answer": "\n\n".join(lines)}
        cited_ids = {c.document_id for c in citations}
        sup_notes = [n for n in db_sup_notes if n.source_document_id in cited_ids or n.target_document_id in cited_ids]
        if VERSION.search(request.question):
            from app.rag.source_planner import CHANGES
            changes = [n for n in db_sup_notes if n.relationship_type in CHANGES]
            ancestors = _lineage(cited_ids, changes, lambda n: n.source_document_id, lambda n: n.target_document_id)
            sup_notes = [n for n in changes if n.source_document_id in ancestors or n.target_document_id in cited_ids]
        if examples:
            sup_notes = []
        confidence = round(max((c.confidence for c in citations), default=0.0), 3)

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
            related_documents=self._get_related_docs(ordered_chunks, catalog),
            supersession_notes=sup_notes,
            evidence_graph=evidence_graph,
            latency_ms=elapsed,
            retrieved_chunk_ids=[c["chunk_id"] for _, c in ranked_chunks[:15]],
            generation_mode=gen_mode,
        )

    def _format_evidence_item(self, score: float, c: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "chunk_id": c.get("chunk_id"),
            "as_of": c.get("as_of"),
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
            return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline), "local_extractive"

        if provider == "ollama":
            try:
                raw = _call_ollama(question, evidence_text, supersession_context, settings.ollama_base_url, settings.ollama_llm_model)
                return raw, f"ollama:{settings.ollama_llm_model}"
            except Exception as e:
                logger.warning(f"Ollama LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline), "local_extractive_fallback"

        if provider == "openai" and settings.llm_api_key:
            try:
                return _call_openai(question, evidence_text, supersession_context, settings.llm_api_key, settings.llm_model), f"openai:{settings.llm_model}"
            except Exception as e:
                logger.warning(f"OpenAI LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline), "local_extractive_fallback"

        if provider == "gemini" and settings.llm_api_key:
            try:
                return _call_gemini(question, evidence_text, supersession_context, settings.llm_api_key, settings.llm_model), f"gemini:{settings.llm_model}"
            except Exception as e:
                logger.warning(f"Gemini LLM failed ({e}); falling back to citation-locked extractive mode.")
                return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline), "local_extractive_fallback"

        return _local_extractive_answer(question, ranked_chunks, db_sup_notes, min_score, focused=not self.baseline), "local_extractive_fallback"

    def _get_related_docs(self, chunks: List[Dict[str, Any]], catalog=None) -> List[Dict[str, Any]]:
        ids = {c["document_id"] for c in chunks if c.get("document_id")}
        if catalog is None:
            catalog = document_catalog(ids)
        return [{k: v for k, v in row.items() if k not in ("document_type", "version")}
                for did, row in catalog.items() if did in ids]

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
