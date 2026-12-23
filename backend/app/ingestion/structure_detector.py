"""
Structure Detector for ReguLens.
Detects hierarchical sections, subsections, parent headings, footnotes,
structured tables, and cross-references (circular IDs, para pointers, annexures).
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from app.ingestion.pdf_extractor import ExtractedDocument
from app.utils.text_utils import detect_cross_references, detect_headings

logger = logging.getLogger(__name__)


@dataclass
class DetectedSection:
    section_number: str
    section_title: str
    section_path: str  # e.g., "1 > 1.2 > 1.2.3"
    parent_section_number: Optional[str]
    page_start: int
    page_end: int
    text: str
    tables: List[Dict[str, Any]] = field(default_factory=list)
    footnotes: List[str] = field(default_factory=list)
    references: List[str] = field(default_factory=list)
    footnote_pages: List[int] = field(default_factory=list)
    level: int = 1
    parent_heading_title: Optional[str] = None


def _determine_level(section_number: str) -> int:
    if not section_number or not re.match(r"[\d.]+", section_number):
        return 1
    return len(section_number.split("."))


def _get_parent_number(section_number: str) -> Optional[str]:
    parts = section_number.split(".")
    if len(parts) <= 1:
        return None
    return ".".join(parts[:-1])


def _build_section_path(section_number: str) -> str:
    parts = section_number.split(".")
    return " > ".join(".".join(parts[: i + 1]) for i in range(len(parts)))


def _extract_footnotes(text: str) -> Tuple[str, List[str]]:
    """Extract footnote lines (e.g., '*', '†', '‡', '§', 'Note:', or trailing numbered notes)."""
    footnotes: List[str] = []
    body_lines: List[str] = []
    in_footnotes = False

    for line in text.split("\n"):
        stripped = line.strip()
        if re.match(r"^(\[\s*\d+\s*\]|[*†‡§]|Note\s*:|Footnote\s*:)\s+[A-Za-z]", stripped) and len(stripped) < 600:
            footnotes.append(stripped)
            in_footnotes = True
            continue
        if in_footnotes and stripped and len(stripped) < 250 and not re.match(r"^\d+(?:\.\d+)*\s+[A-Z]", stripped):
            if footnotes:
                footnotes[-1] = footnotes[-1] + " " + stripped
                continue
        in_footnotes = False
        body_lines.append(line)

    return "\n".join(body_lines), footnotes


def _notes_by_page(text: str, initial: int):
    """Keep note continuation local to a page and preserve the original marker."""
    parts = re.split(r"(\[PAGE \d+\])", text)
    bodies, notes, pages = [], [], []
    page = initial
    for part in parts:
        if re.fullmatch(r"\[PAGE \d+\]", part):
            page = int(part[6:-1])
            bodies.append(part)
            continue
        body, found = _extract_footnotes(part)
        bodies.append(body)
        notes.extend(found)
        pages.extend([page] * len(found))
    return "".join(bodies), notes, pages


def detect_structure(doc: ExtractedDocument) -> List[DetectedSection]:
    """Detect hierarchical regulatory structure from extracted document."""
    logger.info(f"Detecting structure in: {doc.filename}")

    full_text = doc.full_text
    headings = detect_headings(full_text)

    if not headings:
        logger.info("No structured headings detected; creating a single section")
        refs = detect_cross_references(full_text)
        body, footnotes, note_pages = _notes_by_page(full_text, 1)
        tables = [t for p in doc.pages for t in p.tables]
        return [
            DetectedSection(
                section_number="1",
                section_title=doc.metadata.get("title") or doc.filename,
                section_path="1",
                parent_section_number=None,
                page_start=1,
                page_end=doc.total_pages,
                text=body,
                tables=tables,
                footnotes=footnotes, footnote_pages=note_pages,
                references=refs,
                level=1,
            )
        ]

    # Map section_number -> title for parent heading lookup
    prefix = full_text[:headings[0][2]]
    if re.sub(r"\[PAGE \d+\]", "", prefix).strip():
        headings.insert(0, ("0", "Preamble", 0))
    title_map: Dict[str, str] = {}
    sections: List[DetectedSection] = []

    for idx, (sec_num, sec_title, char_offset) in enumerate(headings):
        page_start = 1
        for m in re.finditer(r"\[PAGE (\d+)\]", full_text[:char_offset]):
            page_start = int(m.group(1))

        if idx + 1 < len(headings):
            next_offset = headings[idx + 1][2]
            section_text = full_text[char_offset:next_offset]
        else:
            section_text = full_text[char_offset:]

        page_end = page_start
        for m in re.finditer(r"\[PAGE (\d+)\]", section_text):
            page_end = int(m.group(1))

        level = _determine_level(sec_num)
        parent = _get_parent_number(sec_num)
        parent_title = title_map.get(parent) if parent else None
        path = _build_section_path(sec_num)
        title_map[sec_num] = sec_title

        body, footnotes, note_pages = _notes_by_page(section_text, page_start)
        refs = detect_cross_references(section_text)

        tables = []
        for page in doc.pages:
            if page_start <= page.page_num <= page_end and (page.page_num == page_start or section_text.split(f"[PAGE {page.page_num}]")[-1].strip()):
                tables.extend(page.tables)

        sections.append(
            DetectedSection(
                section_number=sec_num,
                section_title=sec_title,
                section_path=path,
                parent_section_number=parent,
                parent_heading_title=parent_title,
                page_start=page_start,
                page_end=page_end,
                text=body,
                tables=tables,
                footnotes=footnotes, footnote_pages=note_pages,
                references=refs,
                level=level,
            )
        )

    logger.info(f"Detected {len(sections)} sections in {doc.filename}")
    return sections
