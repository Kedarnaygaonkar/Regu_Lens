"""Text utilities for ReguLens — heading, cross-reference, definition, and supersession detection."""
from __future__ import annotations

import re
from typing import List, Tuple


# ─── Section heading patterns for Indian regulatory documents ─────────────────
HEADING_PATTERNS = [
    # "1.", "1.2", "1.2.3", "1.2.3.4" followed by uppercase or title-case text
    re.compile(r"^(\d+(?:\.\d+)*)\s+([A-Z][^\n]{3,})$", re.MULTILINE),
    # Roman numerals: "I.", "II.", etc.
    re.compile(r"^([IVXivx]+\.)\s+([A-Z][^\n]{3,})$", re.MULTILINE),
    # Part / Chapter / Section / Annex / Schedule headers
    re.compile(r"^(PART|CHAPTER|SECTION|ANNEX(?:URE)?|SCHEDULE)\s+([A-Z0-9IVX]+[^\n]{0,80})$", re.MULTILINE | re.IGNORECASE),
    # Alphabetic: "A.", "B.", etc.
    re.compile(r"^([A-Z]\.)\s+([A-Z][^\n]{3,})$", re.MULTILINE),
]

# Supersession language patterns
SUPERSESSION_PATTERNS = [
    re.compile(r"supersed(?:es|ed|ing)", re.IGNORECASE),
    re.compile(r"replac(?:es|ed|ing)", re.IGNORECASE),
    re.compile(r"withdraw(?:s|n|al)?", re.IGNORECASE),
    re.compile(r"amend(?:s|ed|ment)", re.IGNORECASE),
    re.compile(r"in\s+supersession\s+of", re.IGNORECASE),
    re.compile(r"in\s+partial\s+modification\s+of", re.IGNORECASE),
    re.compile(r"stand(?:s)?\s+cancelled", re.IGNORECASE),
    re.compile(r"stand(?:s)?\s+rescinded", re.IGNORECASE),
    re.compile(r"consolidat(?:es|ed|ing)", re.IGNORECASE),
]

CIRCULAR_REF_PATTERN = re.compile(
    r"(?:RBI|SEBI|IRDAI|PFRDA)(?:\s*/\s*[\w.\-]+){2,6}",
    re.IGNORECASE,
)

# Intra/cross-document structural pointers (para 4.2, Annexure II, Section 3(1), etc.)
CROSS_REF_PATTERNS = [
    re.compile(r"\b(?:para(?:graph)?|clause|sub-?clause|rule|regulation|section|sec\.?)\s+\d+(?:\.\d+)*(?:\s*\([a-z0-9ivx]+\))*", re.IGNORECASE),
    re.compile(r"\b(?:annex(?:ure)?|schedule|appendix)\s+[IVX0-9A-Z]+(?:\.\d+)?", re.IGNORECASE),
]

DEFINITION_PATTERN = re.compile(
    r"(?:^\s*(?:\([a-z0-9ivx]+\)|\d+[.)])\s*)?[\"'“‘][A-Za-z][^\"'”’]{1,80}[\"'”’]\s+(?:means|shall\s+mean|includes|refers\s+to)\b",
    re.IGNORECASE | re.MULTILINE,
)


def detect_headings(text: str) -> List[Tuple[str, str, int]]:
    """Return sorted, deduplicated list of (section_number, section_title, char_offset)."""
    headings = []
    for pattern in HEADING_PATTERNS:
        for m in pattern.finditer(text):
            num = m.group(1).strip()
            title = m.group(2).strip() if m.lastindex >= 2 else ""
            # Avoid capturing giant body lines as headings
            if len(title) > 140:
                continue
            headings.append((num, title, m.start()))
    seen = set()
    unique = []
    for h in sorted(headings, key=lambda x: x[2]):
        key = (h[0], h[2])
        if key not in seen:
            seen.add(key)
            unique.append(h)
    return unique


def detect_supersession_language(text: str) -> List[str]:
    """Return list of matching supersession snippets found in text."""
    found = []
    for pat in SUPERSESSION_PATTERNS:
        for m in pat.finditer(text):
            start = max(0, m.start() - 100)
            end = min(len(text), m.end() + 200)
            snippet = text[start:end].replace("\n", " ").strip()
            found.append(snippet)
    return found


def detect_circular_references(text: str) -> List[str]:
    """Return list of regulator circular reference strings (e.g., RBI/2023-24/53)."""
    return sorted({re.sub(r"\s+", "", m.group(0)) for m in CIRCULAR_REF_PATTERN.finditer(text)})


def detect_cross_references(text: str) -> List[str]:
    """Return sorted list of circular refs + internal pointers (para 4.2, Annex I, etc.)."""
    refs = set(detect_circular_references(text))
    for pat in CROSS_REF_PATTERNS:
        for m in pat.finditer(text):
            cleaned = re.sub(r"\s+", " ", m.group(0)).strip()
            if len(cleaned) <= 60:
                refs.add(cleaned)
    return sorted(refs)[:40]


def is_definition_clause(text: str, section_title: str = "") -> bool:
    """Identify whether a chunk/paragraph represents a formal regulatory definition."""
    if section_title and any(k in section_title.lower() for k in ("definition", "definitions", "interpretation", "glossary")):
        if re.search(r"\b(?:means|shall mean|includes|refers to)\b", text, re.IGNORECASE):
            return True
    return bool(DEFINITION_PATTERN.search(text or ""))


def split_into_sentences(text: str) -> List[str]:
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", text)
    return [s.strip() for s in sentences if s.strip()]


def count_tokens_approx(text: str, chars_per_token: int = 4) -> int:
    return len(text) // chars_per_token


def truncate_text(text: str, max_chars: int = 2000, suffix: str = "…") -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars - len(suffix)] + suffix


def clean_extracted_text(text: str) -> str:
    text = re.sub(r"-\n(\w)", r"\1", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
