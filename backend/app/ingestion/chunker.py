"""
Structure-Aware Chunker (System B — ReguLens).

Preserves:
  - Hierarchical section/subsection numbering & parent headings
  - Exact per-chunk page numbers (tracks `[PAGE N]` markers inside multi-page sections)
  - Structured tables (`chunk_type="table"`, headers + rows JSON in metadata, never split)
  - Footnotes (`chunk_type="footnote"`)
  - Formal definition clauses (`chunk_type="definition"`)
  - Prose paragraphs (`chunk_type="prose"`)
  - Cross-references (circular IDs, para pointers, annexures)
"""
from __future__ import annotations

import logging
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple

from app.ingestion.structure_detector import DetectedSection
from app.models.chunk import ChunkModel, ChunkType
from app.utils.hashing import sha256_hash
from app.utils.text_utils import detect_cross_references, is_definition_clause

logger = logging.getLogger(__name__)

PARA_SPLIT = re.compile(r"\n\n+")
SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")
PAGE_MARKER_RE = re.compile(r"\[PAGE (\d+)\]")


def _split_by_page_markers(text: str, default_page: int) -> List[Tuple[int, str]]:
    """Split section text into (page_number, clean_text) segments stripping `[PAGE N]` markers."""
    segments: List[Tuple[int, str]] = []
    current_page = default_page
    last_end = 0

    for m in PAGE_MARKER_RE.finditer(text):
        before = text[last_end : m.start()].strip()
        if before:
            segments.append((current_page, before))
        current_page = int(m.group(1))
        last_end = m.end()

    tail = text[last_end:].strip()
    if tail:
        segments.append((current_page, tail))

    return segments if segments else ([(default_page, text.strip())] if text.strip() else [])


def _split_large_text(text: str, max_chars: int, split_pattern: re.Pattern) -> List[str]:
    if len(text) <= max_chars:
        return [text]

    parts = split_pattern.split(text)
    chunks: List[str] = []
    current: List[str] = []
    current_len = 0

    for part in parts:
        part = part.strip()
        if not part:
            continue
        part_len = len(part)
        if current_len + part_len > max_chars and current:
            chunks.append("\n\n".join(current))
            current = [part]
            current_len = part_len
        else:
            current.append(part)
            current_len += part_len + 2

    if current:
        chunks.append("\n\n".join(current))
    return chunks if chunks else [text[:max_chars]]


def _extract_structured_table(table: Dict[str, Any]) -> Dict[str, Any]:
    """Return structured headers + rows dicts rather than flattened text only."""
    raw_rows = table.get("rows") or []
    cleaned_rows: List[List[str]] = []
    for row in raw_rows:
        cells = [str(cell or "").replace("\n", " ").strip() for cell in row]
        if any(cells):
            cleaned_rows.append(cells)

    if not cleaned_rows:
        return {"headers": [], "rows": [], "row_records": []}

    headers = cleaned_rows[0]
    data_rows = cleaned_rows[1:]
    row_records = [
        {
            (headers[i] if i < len(headers) and headers[i] else f"col_{i+1}"): val
            for i, val in enumerate(r)
        }
        for r in data_rows
    ]
    return {
        "headers": headers,
        "rows": data_rows,
        "row_records": row_records,
        "page": table.get("page"),
    }


def _table_to_markdown(structured: Dict[str, Any]) -> str:
    headers = structured.get("headers") or []
    rows = structured.get("rows") or []
    if not headers:
        return ""
    lines = [
        " | ".join(headers),
        " | ".join(["---"] * len(headers)),
    ]
    for r in rows:
        lines.append(" | ".join(r))
    return "\n".join(lines)


def _make_chunk(
    text: str,
    document_id: str,
    section: DetectedSection,
    section_id: str,
    chunk_index: int,
    page_number: int,
    chunk_type: ChunkType = ChunkType.PROSE,
    document_status: str = "UNKNOWN",
    effective_date: Optional[Any] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> ChunkModel:
    cleaned = text.strip()
    digest = sha256_hash(cleaned)
    chunk_id = str(uuid.uuid4())
    refs = detect_cross_references(cleaned)
    meta = {
        "section_path": section.section_path,
        "section_level": section.level,
        "parent_heading_title": section.parent_heading_title,
        "page_number": page_number,
        "cross_references": refs,
        **(metadata or {}),
    }
    return ChunkModel(
        chunk_id=chunk_id,
        id=chunk_id,
        document_id=document_id,
        section_id=section_id,
        chunk_index=chunk_index,
        text=cleaned,
        chunk_text=cleaned,
        page_number=page_number,
        page_start=page_number,
        page_end=page_number,
        section_number=section.section_number,
        section_title=section.section_title,
        parent_section=section.section_path,
        content_hash=digest,
        hash=digest,
        canonical_chunk_id=chunk_id,
        provenance_refs=[],
        chunk_type=chunk_type,
        document_status=document_status,
        effective_date=effective_date,
        metadata=meta,
    )


def structure_aware_chunk(
    sections: List[DetectedSection],
    document_id: str,
    section_ids: Dict[str, str],
    max_chunk_chars: int = 4096,
    document_status: str = "UNKNOWN",
    effective_date: Optional[Any] = None,
) -> List[ChunkModel]:
    """Generate structure-aware chunks with exact per-chunk pages, tables, footnotes, and definitions."""
    chunks: List[ChunkModel] = []
    global_chunk_index = 0
    seen_table_keys = set()

    for occurrence, section in enumerate(sections):
        sec_id = section_ids.get(f"{occurrence}:occurrence") or section_ids.get(section.section_number) or str(uuid.uuid4())
        for table in section.tables:
            structured = _extract_structured_table(table)
            table_text = _table_to_markdown(structured)
            if not table_text:
                continue
            tkey = (table.get("page", section.page_start), sha256_hash(table_text)[:16])
            if tkey in seen_table_keys:
                continue
            seen_table_keys.add(tkey)
            t_page = table.get("page") or section.page_start
            chunks.append(
                _make_chunk(
                    text=table_text,
                    document_id=document_id,
                    section=section,
                    section_id=sec_id,
                    chunk_index=global_chunk_index,
                    page_number=t_page,
                    chunk_type=ChunkType.TABLE,
                    document_status=document_status,
                    effective_date=effective_date,
                    metadata={
                        "is_table": True,
                        "table_page": t_page,
                        "structured_table": structured,
                    },
                )
            )
            global_chunk_index += 1

        # 2. Body text — exact page segmentation, then paragraph/sentence boundaries
        if section.text.strip():
            for page_num, page_text in _split_by_page_markers(section.text, section.page_start):
                sub_texts = _split_large_text(page_text, max_chunk_chars, PARA_SPLIT)
                for sub in sub_texts:
                    sub = sub.strip()
                    if not sub:
                        continue
                    parts = _split_large_text(sub, max_chunk_chars, SENT_SPLIT) if len(sub) > max_chunk_chars else [sub]
                    for part in parts:
                        part = part.strip()
                        if not part:
                            continue
                        ctype = (
                            ChunkType.DEFINITION
                            if is_definition_clause(part, section.section_title)
                            else ChunkType.PROSE
                        )
                        chunks.append(
                            _make_chunk(
                                text=part,
                                document_id=document_id,
                                section=section,
                                section_id=sec_id,
                                chunk_index=global_chunk_index,
                                page_number=page_num,
                                chunk_type=ctype,
                                document_status=document_status,
                                effective_date=effective_date,
                            )
                        )
                        global_chunk_index += 1

        # 3. Footnotes — chunk separately as `footnote`
        for i, fn in enumerate(section.footnotes):
            fn = fn.strip()
            if fn:
                chunks.append(
                    _make_chunk(
                        text=fn,
                        document_id=document_id,
                        section=section,
                        section_id=sec_id,
                        chunk_index=global_chunk_index,
                        page_number=section.footnote_pages[i] if i < len(section.footnote_pages) else section.page_start,
                        chunk_type=ChunkType.FOOTNOTE,
                        document_status=document_status,
                        effective_date=effective_date,
                    )
                )
                global_chunk_index += 1

        # 4. Cross-references summary chunk (only if non-empty)
        if section.references:
            refs_text = "Cross-references: " + "; ".join(section.references)
            chunks.append(
                _make_chunk(
                    text=refs_text,
                    document_id=document_id,
                    section=section,
                    section_id=sec_id,
                    chunk_index=global_chunk_index,
                    page_number=section.page_start,
                    chunk_type=ChunkType.REFERENCE,
                    document_status=document_status,
                    effective_date=effective_date,
                    metadata={"references": section.references},
                )
            )
            global_chunk_index += 1

    logger.info(
        f"Structure-aware chunker: {len(chunks)} chunks from {len(sections)} sections "
        f"(max_chars={max_chunk_chars})"
    )
    return chunks
