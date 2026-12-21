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
    EvaluationCase,
    EvaluationMetrics,
    EvaluationResult,
    EvaluationSummary,
    QuestionType,
)
from app.models.query import AskRequest, AskResponse
from app.rag.answer_generator import AnswerGenerator
from app.retrieval.keyword_search import tokenize_query
from app.retrieval.vector_search import vector_search

logger = logging.getLogger(__name__)


def _match_doc_sets(retrieved_ids: List[str], retrieved_titles: List[str], case: EvaluationCase) -> tuple[set[str], set[str]]:
    """
    Match retrieved documents against either exact expected_documents (IDs)
    or expected_doc_titles (case-insensitive substring match for real corpora
    whose document_ids are UUIDs generated at ingestion time).
    """
    if case.expected_documents:
        return set(retrieved_ids), set(case.expected_documents)

    if case.expected_doc_titles:
        expected = {t.lower().strip() for t in case.expected_doc_titles}
        matched = set()
        for t in retrieved_titles:
            tl = (t or "").lower()
            for exp in expected:
                if exp in tl:
                    matched.add(exp)
        return matched, expected

    return set(), set()


def _recall_at_k(retrieved: List[str], retrieved_titles: List[str], case: EvaluationCase, k: int) -> float:
    if not case.expected_documents and not case.expected_doc_titles:
        return 1.0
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
        return 1.0 if not retrieved else 0.5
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
        return 1.0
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


def _compute_groundedness(answer: str, citations: List[Dict[str, Any]], abstained: bool, case: EvaluationCase) -> float:
    """
    Measure fraction of answer tokens/claims backed by exact cited snippets.
    For expected abstention cases, properly abstaining yields 1.0.
    """
    if case.expect_abstention or case.question_type == QuestionType.INSUFFICIENT_EVIDENCE:
        return 1.0 if (abstained or "insufficient evidence" in answer.lower()) else 0.0
    if abstained:
        return 0.5
    if not citations:
        return 0.0
    cited_text = " ".join(
        (c.get("exact_snippet") or c.get("text_excerpt") or "") for c in citations
    ).lower()
    if not cited_text.strip():
        return 0.0
    ans_tokens = set(tokenize_query(answer))
    if not ans_tokens:
        return 0.0
    supported = sum(1 for t in ans_tokens if t in cited_text)
    return min(1.0, supported / len(ans_tokens))


def _answer_correctness_heuristic(answer: str, case: EvaluationCase, abstained: bool = False) -> float:
    if case.expect_abstention or case.question_type == QuestionType.INSUFFICIENT_EVIDENCE:
        return 1.0 if (abstained or "insufficient evidence" in answer.lower()) else 0.0

    low = answer.lower()
    if case.expected_keywords:
        hits = sum(1 for kw in case.expected_keywords if kw.lower() in low)
        return hits / len(case.expected_keywords)

    expected = case.expected_answer or ""
    if not expected:
        return 1.0
    expected_nums = set(re.findall(r"\d+(?:\.\d+)?%?", expected.lower()))
    answer_nums = set(re.findall(r"\d+(?:\.\d+)?%?", low))
    if expected_nums:
        return len(expected_nums & answer_nums) / len(expected_nums)
    expected_words = set(tokenize_query(expected))
    if not expected_words:
        return 1.0
    hits = sum(1 for w in expected_words if w in low)
    return min(1.0, hits / len(expected_words))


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
        use_cross_document_reasoning=case.requires_multiple_documents,
    )

    abstained = False
    try:
        response: AskResponse = generator.answer(request)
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
    groundedness = _compute_groundedness(answer, citations, abstained, case)
    correctness = _answer_correctness_heuristic(answer, case, abstained)

    # Citation accuracy
    if not case.expected_documents and not case.expected_doc_titles:
        citation_accuracy = 1.0 if abstained else 0.0
    elif case.expected_documents:
        cited_ids = {c.get("document_id", "") for c in citations}
        exp = set(case.expected_documents)
        citation_accuracy = len(cited_ids & exp) / max(len(exp), 1)
    else:
        cited_titles = [(c.get("doc_title") or c.get("title") or "").lower() for c in citations]
        exp_t = [t.lower().strip() for t in case.expected_doc_titles]
        hits = sum(1 for e in exp_t if any(e in ct for ct in cited_titles))
        citation_accuracy = hits / max(len(exp_t), 1)

    # Supersession / drift accuracy
    if case.requires_supersession_reasoning or case.question_type in (
        QuestionType.SUPERSESSION, QuestionType.CONTRADICTION_DRIFT, QuestionType.GUIDANCE_VS_BINDING
    ):
        kws = ["supersed", "replac", "amend", "binding", "non-binding", "brochure", "master direction", "current", "historical", "prevail"]
        hits = sum(1 for kw in kws if kw in answer.lower())
        supersession_acc = min(1.0, hits / 2.0)
    else:
        supersession_acc = 1.0

    cross_doc_acc = (1.0 if len(retrieved_docs) >= 2 else 0.0) if case.requires_multiple_documents else 1.0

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
        latency=round(elapsed, 2),
    )


def run_naive_rag_evaluation(
    case: EvaluationCase,
    embedding_provider=None,
    k: int = 10,
) -> EvaluationResult:
    """System A — Naive RAG baseline (fixed-size naive chunks, vector search only)."""
    start = time.time()
    query_embedding = []
    if embedding_provider:
        try:
            query_embedding = embedding_provider.embed_query(case.question)
        except Exception:
            pass

    results = vector_search(
        query_embedding=query_embedding,
        top_k=k,
        include_superseded=True,
        chunking_strategy="naive",
    )

    retrieved_docs: List[str] = []
    retrieved_titles: List[str] = []
    for r in results:
        did = r.get("document_id", "")
        dt = r.get("metadata", {}).get("doc_title", "")
        if did and did not in retrieved_docs:
            retrieved_docs.append(did)
            retrieved_titles.append(dt)

    retrieved_chunks = [r.get("chunk_id", "") for r in results]
    context = "\n\n".join((r.get("text") or "") for r in results[:5])
    answer = f"[Naive RAG] Retrieved context:\n{context[:1000]}"
    elapsed = (time.time() - start) * 1000

    recall = _recall_at_k(retrieved_docs, retrieved_titles, case, k)
    precision = _precision_at_k(retrieved_docs, retrieved_titles, case, k)
    mrr = _mrr(retrieved_docs, retrieved_titles, case)
    correctness = _answer_correctness_heuristic(answer, case, abstained=False)

    metrics = EvaluationMetrics(
        recall_at_k=round(recall, 4),
        precision_at_k=round(precision, 4),
        mrr=round(mrr, 4),
        groundedness=0.0,  # Naive RAG provides no citation-locked claims
        answer_correctness=round(correctness, 4),
        citation_accuracy=0.0,
        supersession_accuracy=0.0,
        cross_document_accuracy=1.0 if (not case.requires_multiple_documents or len(retrieved_docs) >= 2) else 0.0,
        latency_ms=round(elapsed, 2),
    )

    return EvaluationResult(
        case_id=case.case_id,
        system_name="naive_rag",
        retrieved_documents=retrieved_docs,
        retrieved_chunks=retrieved_chunks,
        answer=answer,
        citations=[],
        abstained=False,
        metrics=metrics,
        latency=round(elapsed, 2),
    )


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
        avg = EvaluationMetrics(
            recall_at_k=round(sum(r.metrics.recall_at_k for r in results) / n, 4),
            precision_at_k=round(sum(r.metrics.precision_at_k for r in results) / n, 4),
            mrr=round(sum(r.metrics.mrr for r in results) / n, 4),
            groundedness=round(sum(r.metrics.groundedness for r in results) / n, 4),
            answer_correctness=round(sum(r.metrics.answer_correctness for r in results) / n, 4),
            citation_accuracy=round(sum(r.metrics.citation_accuracy for r in results) / n, 4),
            supersession_accuracy=round(sum(r.metrics.supersession_accuracy for r in results) / n, 4),
            cross_document_accuracy=round(sum(r.metrics.cross_document_accuracy for r in results) / n, 4),
            latency_ms=round(sum(r.metrics.latency_ms for r in results) / n, 2),
        ) if n > 0 else EvaluationMetrics()

        summaries[sys_name] = EvaluationSummary(
            system_name=sys_name,
            total_cases=n,
            metrics=avg,
            results=results,
        )

    return summaries
