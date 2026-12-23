"""
Evaluation engine for ReguLens.
Runs real-RBI golden evaluation cases against Naive RAG (System A) and ReguLens (System B).
Computes: Recall@K, Precision@K, MRR, Groundedness, Answer Correctness,
Citation Accuracy, Supersession Accuracy, Cross-Document Accuracy, Latency.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.config import get_settings
from app.database import Collections, get_sync_db
from app.models.evaluation import (
    EvaluationCase, average_metric,
    EvaluationMetrics,
    EvaluationResult,
    EvaluationSummary,
    QuestionType,
)
from app.models.query import AskRequest, AskResponse
from app.rag.answer_generator import AnswerGenerator
from app.retrieval.keyword_search import tokenize_query


logger = logging.getLogger(__name__)


def _recall_at_k(retrieved: List[str], retrieved_titles: List[str], case: EvaluationCase, k: int) -> float:
    if not case.expected_documents and not case.expected_doc_titles:
        return 0.0
    if case.expected_documents:
        ret = set(retrieved[:k])
        exp = set(case.expected_documents)
        return len(ret & exp) / max(len(exp), 1)
    expected = {t.lower().strip() for t in case.expected_doc_titles}
    found = set()
    for t in retrieved_titles[:k]:
        tl = (t or "").lower()
        for e in expected:
            if e in tl:
                found.add(e)
    return len(found) / max(len(expected), 1)


def _precision_at_k(retrieved: List[str], retrieved_titles: List[str], case: EvaluationCase, k: int) -> float:
    if not case.expected_documents and not case.expected_doc_titles:
        return 0.0
    pool = retrieved[:k] if case.expected_documents else retrieved_titles[:k]
    if not pool:
        return 0.0
    denom = min(k, len(pool))
    if case.expected_documents:
        exp = set(case.expected_documents)
        hits = sum(1 for r in pool if r in exp)
    else:
        exp_t = [t.lower().strip() for t in case.expected_doc_titles]
        hits = sum(1 for r in pool if any(e in (r or "").lower() for e in exp_t))
    return hits / max(denom, 1)


def _mrr(retrieved: List[str], retrieved_titles: List[str], case: EvaluationCase) -> float:
    if not case.expected_documents and not case.expected_doc_titles:
        return 0.0
    if case.expected_documents:
        exp = set(case.expected_documents)
        for rank, r in enumerate(retrieved, 1):
            if r in exp:
                return 1.0 / rank
    else:
        exp_t = [t.lower().strip() for t in case.expected_doc_titles]
        for rank, r in enumerate(retrieved_titles, 1):
            if any(e in (r or "").lower() for e in exp_t):
                return 1.0 / rank
    return 0.0


def reference_f1(text, reference):
    """Multiset token F1, preserving numbers and negatives. This is lexical similarity."""
    from collections import Counter
    def tokens(s):
        return Counter(re.findall(r"\d+(?:\.\d+)?%?|[a-z]+", s.casefold()))
    actual, expected = tokens(text), tokens(reference)
    return 2 * sum((actual & expected).values()) / max(1, sum(actual.values()) + sum(expected.values()))


def verified_citations(citations, retrieved):
    ids = list({c["chunk_id"] for c in citations} & set(retrieved))
    chunks = {c["chunk_id"]: c for c in get_sync_db()[Collections.CHUNKS].find(
        {"chunk_id": {"$in": ids}}, {"embedding": 0})}
    verified = []
    for citation in citations:
        chunk = chunks.get(citation["chunk_id"])
        quote = citation.get("exact_snippet")
        if (chunk and quote and quote in chunk["text"]
                and citation["document_id"] == chunk["document_id"]
                and citation.get("page") == chunk.get("page_start")):
            verified.append(citation)
    return verified


def load_golden_rbi_cases() -> List[Dict[str, Any]]:
    """Load the golden real-RBI evaluation dataset from data/rbi_eval/golden_rbi_eval.json."""
    settings = get_settings()
    path = Path(settings.rbi_eval_dir) / "golden_rbi_eval.json"
    if not path.exists():
        logger.warning(f"Golden RBI evaluation file not found at {path}")
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("cases", data if isinstance(data, list) else [])


def run_evaluation_case(
    case: EvaluationCase,
    system_name: str,
    generator: AnswerGenerator,
    embedding_provider=None,
    k: int = 10,
) -> EvaluationResult:
    start = time.time()

    request = AskRequest(
        question=case.question,
        top_k=k,
        include_superseded=True,
        use_cross_document_reasoning=case.requires_multiple_documents and system_name != "naive_rag",
    )

    abstained = False
    notes = []
    try:
        response: AskResponse = generator.answer(request)
        notes = response.supersession_notes
        answer = response.answer
        abstained = response.abstained
        citations = [c.model_dump() for c in response.citations]
        retrieved_chunks = response.retrieved_chunk_ids
        retrieved_docs: List[str] = []
        retrieved_titles: List[str] = []
        for ev in response.evidence:
            did = ev.get("document_id", "")
            dt = ev.get("doc_title") or ev.get("document_title", "")
            if did and did not in retrieved_docs:
                retrieved_docs.append(did)
                retrieved_titles.append(dt)
    except Exception as e:
        logger.error(f"Evaluation case {case.case_id} failed: {e}")
        answer = ""
        citations = []
        retrieved_chunks = []
        retrieved_docs = []
        retrieved_titles = []

    elapsed = (time.time() - start) * 1000

    recall = _recall_at_k(retrieved_docs, retrieved_titles, case, k)
    precision = _precision_at_k(retrieved_docs, retrieved_titles, case, k)
    mrr = _mrr(retrieved_docs, retrieved_titles, case)
    verified = verified_citations(citations, retrieved_chunks)
    cited = [c["document_id"] for c in verified]
    titles = [c["title"] for c in verified]
    expected_absence = case.expect_abstention or case.question_type == QuestionType.INSUFFICIENT_EVIDENCE
    excluded = []
    if expected_absence:
        excluded.extend(["recall_at_k", "precision_at_k", "mrr", "groundedness", "citation_accuracy"])
    groundedness = len(verified) / max(1, len(citations))
    citation_accuracy = _recall_at_k(cited, titles, case, len(cited))
    correctness = float(abstained) if expected_absence else reference_f1(
        " ".join(c["exact_snippet"] for c in verified), case.expected_answer
    )
    if case.question_type != QuestionType.SUPERSESSION:
        excluded.append("supersession_accuracy")
    if not case.requires_multiple_documents:
        excluded.append("cross_document_accuracy")
    cross_doc_acc = float(len(set(cited)) >= 2 and citation_accuracy == 1)
    supersession_acc = float(citation_accuracy == 1 and any(
        n.source_document_id in cited and n.target_document_id in cited
        and n.relationship_type in ("REPLACES", "CONSOLIDATES", "SUPERSEDES", "AMENDS")
        for n in notes
    ))

    metrics = EvaluationMetrics(
        recall_at_k=round(recall, 4),
        precision_at_k=round(precision, 4),
        mrr=round(mrr, 4),
        groundedness=round(groundedness, 4),
        answer_correctness=round(correctness, 4),
        citation_accuracy=round(citation_accuracy, 4),
        supersession_accuracy=round(supersession_acc, 4),
        cross_document_accuracy=round(cross_doc_acc, 4),
        latency_ms=round(elapsed, 2),
    )

    return EvaluationResult(
        case_id=case.case_id,
        system_name=system_name,
        retrieved_documents=retrieved_docs,
        retrieved_chunks=retrieved_chunks[:20],
        answer=answer,
        citations=citations,
        abstained=abstained,
        metrics=metrics,
        excluded_metrics=excluded,
        latency=round(elapsed, 2),
    )


def run_naive_rag_evaluation(case: EvaluationCase, embedding_provider=None, k=10):
    generator = AnswerGenerator(embedding_provider=embedding_provider, baseline=True)
    return run_evaluation_case(case, "naive_rag", generator, embedding_provider, k=k)


def run_full_evaluation(
    system: str = "both",
    case_ids: Optional[List[str]] = None,
    embedding_provider=None,
    top_k: int = 10,
) -> Dict[str, EvaluationSummary]:
    db = get_sync_db()
    query: Dict[str, Any] = {}
    if case_ids:
        query["case_id"] = {"$in": case_ids}

    cases_raw = list(db[Collections.EVALUATION_CASES].find(query, {"_id": 0}))
    cases = [EvaluationCase(**c) for c in cases_raw]
    if not cases:
        logger.warning("No evaluation cases found in database")
        return {}

    generator = AnswerGenerator(embedding_provider=embedding_provider)
    summaries: Dict[str, EvaluationSummary] = {}

    systems_to_run = []
    if system in ("regulens", "both"):
        systems_to_run.append("regulens")
    if system in ("naive_rag", "both"):
        systems_to_run.append("naive_rag")

    for sys_name in systems_to_run:
        results = []
        for case in cases:
            if sys_name == "regulens":
                result = run_evaluation_case(case, "regulens", generator, embedding_provider, k=top_k)
            else:
                result = run_naive_rag_evaluation(case, embedding_provider, k=top_k)

            db[Collections.EVALUATION_RESULTS].update_one(
                {"case_id": result.case_id, "system_name": result.system_name},
                {"$set": result.model_dump()},
                upsert=True,
            )
            results.append(result)

        n = len(results)
        rows = [r.model_dump() for r in results]
        avg = EvaluationMetrics(**{key: average_metric(rows, key) for key in EvaluationMetrics.model_fields})
        summaries[sys_name] = EvaluationSummary(
            system_name=sys_name,
            total_cases=n,
            metrics=avg,
            results=results,
        )

    return summaries
