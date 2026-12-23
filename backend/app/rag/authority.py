"""Illustrate the distinction between advice and obligations using dated sources."""
import re
from collections import defaultdict
from functools import lru_cache

from app.database import Collections, get_sync_db
from app.rag.source_planner import _anchors
from app.retrieval.hybrid_retriever import _enrich_with_document_info
from app.retrieval.keyword_search import _CHUNK_PROJECTION, tokenize_query

_ADVICE = re.compile(r"\b(?:never|avoid|beware|should|do not|don't|advised|recommended)\b", re.I)
_DUTY = re.compile(r"\b(?:shall(?: not)?|must(?: not)?|prohibited|required)\b", re.I)
_GENERAL = set("bank banks customers customer shall must avoid never should please always account accounts".split())


@lru_cache(maxsize=2048)
def _source_lines(text, pattern):
    """Cache immutable source features only, separately for each modality."""
    text = " ".join(text.split())
    if not pattern.search(text):
        return ()
    lines = []
    for line in re.split(r"(?<=[.?!])\s+(?=[A-Z(])|[➢•]", text):
        line = re.sub(r"\s+\d+\.$", "", line.strip())
        if not 30 <= len(line) <= 450 or "|" in line or not pattern.search(line):
            continue
        if re.search(r"\b(?:shall|must)\s+not\s+only\b", line, re.I):
            continue
        terms = frozenset(re.sub(r"(?:ed|e|s)$", "", t) for t in tokenize_query(line)
                          if len(t) > 3 and t not in _GENERAL)
        lines.append((line, terms))
    return tuple(lines)


def _candidate_pairs(advice, rules):
    """An overlapping pair always outranks every disjoint pair. Keep stable order."""
    postings = defaultdict(list)
    for i, (_, _, words) in enumerate(rules):
        for word in words:
            postings[word].append(i)
    found = False
    for item in advice:
        for i in sorted({i for word in item[2] for i in postings.get(word, ())}):
            found = True
            yield item, rules[i]
    if not found:
        # All overlaps are zero. The shortest advice line wins for every rule.
        shortest = min(advice, key=lambda item: len(item[1]))
        for rule in rules:
            yield shortest, rule


def _examples(db, doc, pattern, index, literal=None):
    query = {"document_id": doc["document_id"], "metadata.chunking_strategy": "structure_aware",
             "chunk_type": {"$ne": "reference"}}
    seen = set()
    if index is None:
        chunks = db[Collections.CHUNKS].find(query, _CHUNK_PROJECTION).limit(1200)
    else:
        ids = sorted(index.documents.get(doc["document_id"], ()))[:1200]
        # For a quoted modality the first word is necessary even if the PDF
        # splits the phrase over two lines. The original regex is still authoritative.
        chunks = (index.rows[i] for i in ids
                  if index.rows[i].get("chunk_type") != "reference"
                  and (not literal or literal in index.text_lower[i]))
    for chunk in chunks:
        for line, terms in _source_lines(chunk["text"], pattern):
            if line in seen:
                continue
            seen.add(line)
            yield chunk, line, terms
            if len(seen) >= 80:
                return


def authority_examples(question, filters, snapshot, index_provider, catalog=None):
    """Return None for ordinary queries, [] for an unsupported authority comparison."""
    if not re.search(r"\b(?:non[- ]binding|advisory|guidance)\b", question, re.I):
        return None
    if not re.search(r"\b(?:operative|prevails?|precedence|takes priority|overrides?|governs?)\b", question, re.I):
        return None
    if set(filters) - {"as_of"}:
        return None
    specs = re.findall(r"\b((?:19|20)\d{2})\s+(?:[A-Z]{2,6}\s+)?(master direction|circular|brochure|policy|booklet|guidelines?)\b", question, re.I)
    if len(specs) != 2:
        return None
    day = filters.get("as_of")
    statuses, eligible, _ = snapshot(day)
    db = get_sync_db()
    roles = {"binding": [], "non_binding_guidance": []}
    docs = [d for did, d in catalog.items() if did in eligible] if catalog is not None else list(db[Collections.DOCUMENTS].find({"document_id": {"$in": sorted(eligible)}},
        {"document_id": 1, "source_type": 1, "publication_date": 1, "binding_status": 1,
         "issuer": 1, "title": 1, "doc_title": 1}))
    if _anchors(question, docs):
        return None
    matched_specs = set()
    for doc in docs:
        role = doc.get("binding_status")
        if role not in roles or statuses[doc["document_id"]] in ("SUPERSEDED", "HISTORICAL"):
            continue
        if re.search(r"\bRBI\b", question) and not re.search(r"\b(?:RBI|Reserve Bank of India)\b",
                " ".join(str(doc.get(k) or "") for k in ("issuer", "title", "doc_title")), re.I):
            continue
        for idx, (year, kind) in enumerate(specs):
            kind = kind.lower().replace(" ", "_")
            if kind == "booklet":
                kind = "brochure"
            if doc.get("source_type") == kind and str(doc.get("publication_date"))[:4] == year:
                matched_specs.add(idx)
                roles[role].append(doc)
                break
    if len(matched_specs) != 2 or not all(roles.values()) or sum(map(len, roles.values())) > 4:
        return []
    quoted = re.search(r"""["'‘“](shall not|must not|shall|must|prohibited|required)['"’”]""", question, re.I)
    duty = re.compile(r"\b" + quoted[1] + r"\b", re.I) if quoted else _DUTY
    index = index_provider()
    advice = [item for d in roles["non_binding_guidance"] for item in _examples(db, d, _ADVICE, index)]
    literal = quoted[1].lower().split()[0] if quoted else None
    rules = [item for d in roles["binding"] for item in _examples(db, d, duty, index, literal)]
    if not advice or not rules:
        return []
    # Prefer a pair that shares concrete subject vocabulary. A shared subject
    # does not establish a conflict or a formal version relationship.
    # The same rule can participate in hundreds of comparisons.
    direct_rules = {b[1]: not re.search(r"\b(?:there|which) shall not\b", b[1], re.I) for b in rules}

    def rank(pair):
        a, b = pair
        shared = a[2] & b[2]
        direct = direct_rules[b[1]]
        return (len(shared), direct, sum(map(len, shared)), -len(a[1])-len(b[1]))
    # Show at most one illustration per source related to the main example.
    primary = max(_candidate_pairs(advice, rules), key=rank)
    selected = {item[0]["document_id"]: item for item in primary}
    for a in advice:
        did = a[0]["document_id"]
        if did not in selected or rank((a, primary[1])) > rank((selected[did], primary[1])):
            selected[did] = a


    def related(item):
        shared = item[2] & (primary[0][2] | primary[1][2])
        return (item[1].endswith("."), len(shared), rank((primary[0], item)))

    for b in rules:
        did = b[0]["document_id"]
        if did == primary[1][0]["document_id"] or not b[2] & (primary[0][2] | primary[1][2]):
            continue
        if did not in selected or related(b) > related(selected[did]):
            selected[did] = b
    rows = []
    for source, line, _ in selected.values():
        chunk = dict(source)
        chunk["_example"] = line
        chunk["_ambiguous"] = any(len(group) > 1 for group in roles.values())
        rows.append(chunk)
    for row in _enrich_with_document_info(rows, catalog):
        row["document_status"] = statuses[row["document_id"]]
        if day:
            row["as_of"] = str(day)
    return rows
