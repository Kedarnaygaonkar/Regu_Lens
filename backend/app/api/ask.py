"""
Ask API route.
POST /ask — Citation-locked RAG question answering with provenance & drift warnings.
"""
from __future__ import annotations

from fastapi import APIRouter

from app.embeddings import get_configured_embedding_provider
from app.models.query import AnswerStatus, AskRequest, AskResponse
from app.rag.answer_generator import AnswerGenerator

router = APIRouter(tags=["Ask"])


@router.post("/ask", response_model=AskResponse, summary="Ask a regulatory question")
def ask(request: AskRequest):
    """
    Ask a question across the RBI corpus (or scoped to `document_id`).
    Returns citation-locked claims with doc title, page/clause, exact snippet,
    confidence score, drift warnings, and abstains cleanly when unsupported.
    """
    emb_provider = get_configured_embedding_provider()
    generator = AnswerGenerator(embedding_provider=emb_provider)
    try:
        return generator.answer(request)
    except Exception as exc:
        return AskResponse(
            question=request.question,
            answer=f"An error occurred while generating the answer: {exc}",
            status=AnswerStatus.INSUFFICIENT_EVIDENCE,
            confidence=0.0,
            abstained=True,
            abstention_reason=str(exc),
            citations=[],
            supersession_notes=[],
            evidence=[],
            related_documents=[],
            latency_ms=0.0,
        )
