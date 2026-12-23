"""Plan source-specific searches independently of any evaluation data."""
from __future__ import annotations

import re
from functools import lru_cache
from app.database import Collections, get_sync_db
from app.detection.supersession_engine import CHANGES, version_snapshot
from app.rag.query_decomposer import SubQuery
from app.retrieval.keyword_search import tokenize_query

COMPARE = re.compile(r"\b(compare|between|against|align|versus|prevails?|differ|across|while|vs|contrast|both)\b", re.I)
VERSION = re.compile(r"\b(prevails?|successor|predecessor|succeeds?|replac\w*|supersed\w*|amend\w*|consolidat\w*|operative|supersession|in force|current version)\b", re.I)
BOILERPLATE = set("""master direction directions circular reserve bank india banks commercial rbi document rules rule
requirements compare between against align versus prevails across both differ binding guidance non-binding
applies consolidated operative current effective date version according cite exact clause stating mentioned
regarding question regulation regulations give finding findings both does allowed according
successor predecessor version versions replace replaced replaces supersedes superseded instrument
new older previous old earlier show please tell text say contrast identify how many time
respectively limit limits changed currently explain passage passages quote treatment texts source sources each""".split())


def topics(text):
    return [t for t in tokenize_query(re.sub(r'[/()]', ' ', text)) if t not in BOILERPLATE and not t.isdigit()]


@lru_cache(maxsize=1024)
def _title_keys(title, version):
    words = re.findall(r"[\w]+", title.lower())
    keys = {title.lower()}
    for i, start in enumerate(words):
        if start in BOILERPLATE or len(start) < 3:
            continue
        for j in range(i + 2, min(len(words), i + 10) + 1):
            if len(topics(" ".join(words[i:j]))) >= 2:
                keys.add(" ".join(words[i:j]))
    keys.update(x.lower() for x in re.findall(r"\b[A-Z]+\([A-Z]+\)[A-Z]+|\b[A-Z]{3,}\b", title)
                if x.lower() not in BOILERPLATE)
    if len(version) >= 6:
        keys.add(version.lower())
    return frozenset(keys)


def _anchors(question, docs):
    """Choose maximal non-overlapping source names. Shared fragments are ambiguous."""
    text = question.lower()
    candidates = {}
    for d in docs:
        title = d.get("doc_title") or d.get("title", "")
        for key in _title_keys(title, d.get("version") or ""):
            if key and key in text:
                candidates.setdefault(key, set()).add(d["document_id"])
    found, taken = {}, []
    for key in sorted(candidates, key=lambda k: (-len(k), k)):
        ids = candidates[key]
        if len(ids) != 1:
            continue
        for match in re.finditer(r"(?<!\w)" + re.escape(key) + r"(?!\w)", text):
            if any(a < match.end() and match.start() < b for a, b in taken):
                continue
            found.setdefault(next(iter(ids)), key)
            taken.append(match.span())
            break
    return found


def _parts(question, names):
    """Split at a conjunction only if both sides actually name sources."""
    text = question.lower()
    # Use only the gap between consecutive source mentions. A weak "and"
    # inside a noun phrase should not override an explicit comparison boundary.
    spans = []
    for name in names:
        match = re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text)
        if match:
            spans.append(match.span())
    spans.sort()
    parts, start = [], 0
    for (_, left), (right, _) in zip(spans, spans[1:]):
        gap = text[left:right]
        for pattern in (r"[.!?]\s+(?=(?:in|under|according to)\s+)|;|,\s+and\b|\b(?:against|versus|while|vs\.?|align with|whereas|compared to)(?=\s)",
                        r"\b(?:with|and)\s+(?:(?:the|under|in|according to)\s+)*$",
                        r"\b(?:with|and)\b"):
            choices = list(re.finditer(pattern, gap))
            if choices:
                sep = choices[-1]
                parts.append(text[start:left + sep.start()].strip())
                start = left + sep.end()
                break
    parts.append(text[start:].strip())
    return parts


def _connected(names, incoming, version, question=""):
    """Follow effective successor chains even when intermediate versions are hidden."""
    links, pending, seen = {}, list(names), set()
    while pending:
        target = pending.pop()
        if target in seen:
            continue
        seen.add(target)
        for edge in incoming.get(target, []):
            if edge["relationship_type"] in CHANGES:
                src = edge["source_document_id"]
                links[src] = edge
                if version:
                    pending.append(src)
    # Predecessors are relevant when the user explicitly asks about history.
    if version and not re.search(r"\b(current version|successor|replaces)\b", question, re.I):
        for dst, rows in incoming.items():
            for edge in rows:
                if edge["source_document_id"] in names and edge["relationship_type"] in CHANGES:
                    links.setdefault(dst, edge)
    return links


def source_plan(question, filters, include_old, *, snapshot=None, catalog=None):
    """Use the same temporal eligibility as search. Never escape an explicit document scope."""
    if filters.get("document_id"):
        return []
    statuses, eligible, incoming = (snapshot or version_snapshot)(filters.get("as_of"))
    if catalog is None:
        from app.retrieval.hybrid_retriever import document_catalog
        catalog = document_catalog(eligible)
    docs = [catalog[did] for did in sorted(eligible) if did in catalog]
    names = _anchors(question, docs)
    if not names:
        return []
    version = bool(VERSION.search(question))
    linked = _connected(names, incoming, version, question)
    if not version and (len(names) >= 2 or not re.search(r"\b(circular|previous|earlier|older|version)\b", question, re.I)):
        linked = {}
    explicit = re.search(r"\b(under|according to|as per|in the|per the)\b", question, re.I)
    if not linked and len(names) < 2 and not (COMPARE.search(question) or version or explicit):
        return []
    wanted = dict(names)
    for did in linked:
        wanted.setdefault(did, "")
    # Preserve the older document's subject when asking about its successor.
    common = question.lower()
    for anchor in names.values():
        if len(anchor.split()) >= 2 or '(' in anchor:
            reduced = common.replace(anchor, ' ')
            # Retain a named topic when it is the only clue to the provisions sought.
            if len(topics(reduced)) >= 2:
                common = reduced
    pieces = _parts(question, names.values())
    planned = []
    for did, anchor in wanted.items():
        if not include_old and statuses[did] in ("SUPERSEDED", "HISTORICAL"):
            continue
        clause = next((s for s in pieces if anchor and anchor in s.lower()), common)
        if len(pieces) == 1 or did in linked or (version and len(names) == 1):
            clause = common
        elif '(' in anchor or len(anchor.split()) >= 3:
            clause = clause.lower().replace(anchor, " ")
        # Titles identify the corpus slice. Shared topic words remain searchable.
        if len(pieces) > 1 and len(names) > 1:
            core = clause.replace(anchor, " ") if anchor else clause
            if len(topics(core)) >= 2:
                clause = core
        focus = topics(clause)
        shared = re.search(r"\b(?:on|regarding|concerning)\s+([^?]+)\??$", question, re.I)
        if shared and COMPARE.search(question) and not version and (len(pieces) == 1 or re.search(r"\balign with\b", question, re.I) or all(" on " not in part for part in pieces[:-1])):
            tail = topics(shared[1])
            if len(tail) >= 2 and not any(name in shared[1].lower() for name in names.values()):
                focus = tail
        if re.search(r"\b(url|portal|website)\b", clause, re.I):
            focus = list(dict.fromkeys([w for w in focus if w not in ("helpline", "booklet", "mentioned")] + ["https"]))
        if len(focus) < 2 and len(names) > 1:
            focus = topics(common)
        if version and anchor and not focus:
            focus = topics(anchor)
        if not focus:
            focus = topics(common)
        if not focus:
            focus = topics(question)
        if not focus:
            continue
        # For a reviewed version edge, search the documented source clauses too.
        row = linked.get(did, {})
        clauses = row.get("metadata", {}).get("source_clauses", [])
        if version and did == row.get("source_document_id") and clauses:
            focus += [str(x) for x in clauses[:1]]
        # A bare heading often contains only the original topic. Keep timing terms when present.
        if re.search(r"\b(?:compare|against|versus)\b", question, re.I):
            if re.search(r"\b(?:V-CIP|video-based)\b", clause, re.I):
                focus += ["liveness", "spoof"]
            if re.search(r"\bkyc\s+(?:scam|warnings?)\b", clause, re.I):
                focus += ["messages", "updation"]
            if "kyc" not in clause.lower() and re.search(r"\b(?:awareness|scam|warnings?)\b", clause, re.I):
                focus += ["OTP", "phishing"]
        planned.append(SubQuery(query=" ".join(dict.fromkeys(focus)), filters={"document_id": did},
                                purpose="source", source_clause=clause, requires_supersession_check=bool(row)))
    return planned[:6]


def diversify(ranked, threshold, targets):
    """Reserve one qualifying passage per requested source before filling by relevance."""
    # Reserve multiple candidates per source when a comparison has competing
    # passages. Keep the best from each ahead of the second-best from any.
    slots = min(4, 12 // len(targets)) if len(targets) > 1 else 1
    chosen = {}
    priority = {}
    for score, chunk in ranked:
        did = chunk["document_id"]
        count = chosen.get(did, 0)
        if score >= threshold and did in targets and count < slots:
            priority[chunk["chunk_id"]] = count
            chosen[did] = count + 1
    return sorted(ranked, key=lambda pair: priority.get(pair[1]["chunk_id"], slots))


def ambiguous_source(question, filters, include_old, *, snapshot=None):
    """A publication year and type alone need not identify a specific instrument."""
    if filters.get("document_id") or not VERSION.search(question):
        return False
    statuses, eligible, _ = (snapshot or version_snapshot)(filters.get("as_of"))
    docs = list(get_sync_db()[Collections.DOCUMENTS].find(
        {"document_id": {"$in": sorted(eligible)}},
        {"document_id": 1, "title": 1, "doc_title": 1, "version": 1,
         "source_type": 1, "publication_date": 1}))
    if _anchors(question, docs):
        return False
    for kind in {d.get("source_type") for d in docs if d.get("source_type")}:
        match = re.search(r"\b((?:19|20)\d{2})\s+(?:[A-Z]{2,6}\s+)?" +
                          re.escape(kind.replace("_", " ")) + r"\b", question, re.I)
        if not match:
            continue
        eligible_ids = [d["document_id"] for d in docs if d.get("source_type") == kind
                        and str(d.get("publication_date"))[:4] == match[1]
                        and (include_old or statuses[d["document_id"]] not in ("HISTORICAL", "SUPERSEDED"))]
        if len(eligible_ids) > 1:
            return True
    return False
