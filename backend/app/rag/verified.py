"""Check rendered evidence against the immutable source spans locked by retrieval."""
import re

_REF = re.compile(r"\[E(\d+)\]")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_WORDS = {"two": "2", "eight": "8", "ten": "10"}


def _numbers(text):
    values = set(_NUMBER.findall(text))
    for word, digit in _WORDS.items():
        if word in text.lower().split():
            values.add(digit)
    return values


def verified(answer, citations, locked, preface=()):
    """Check coverage, exact source identity and numeric support per cited line.

    This checks provenance, not arbitrary natural-language entailment. Only use
    with constrained renderers. Version descriptions are checked separately.
    """
    if not citations or set(_REF.findall(answer)) != {str(i) for i in range(1, len(citations)+1)}:
        return False
    for c in citations:
        if not c.exact_snippet or not any(
                c.chunk_id == old.chunk_id and c.document_id == old.document_id
                and c.page == old.page and c.document_status == old.document_status
                and c.binding_status == old.binding_status and c.title == old.title
                and c.text_excerpt == original and c.exact_snippet in original
                and c.claim_supported and c.claim_supported in original
                for old, original in locked):
            return False
    for line in answer.splitlines():
        if not _NUMBER.search(_REF.sub("", line)) or line in preface:
            continue
        refs = [citations[int(i)-1] for i in _REF.findall(line)]
        if not refs:
            return False
        support = " ".join(c.text_excerpt + " " + c.title for c in refs)
        if not _numbers(_REF.sub("", line)) <= _numbers(support):
            return False
    return True


def restore(locked, preface):
    """Discard unverified highlights and summaries, keeping status and scope."""
    citations = [c.model_copy(update={"exact_snippet": text, "claim_supported": text})
                 for c, text in locked]
    rows = [f"{c.document_status} · {c.title} — {c.exact_snippet} [E{i}]"
            for i, c in enumerate(citations, 1)]
    return "\n\n".join([*preface, *rows]), citations
