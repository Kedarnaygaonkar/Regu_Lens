"""Bounded local search index. Store source features only, never prompts or answers."""
from collections import Counter, defaultdict
from math import log
from functools import lru_cache
from threading import RLock
from time import monotonic
from urllib.parse import urlsplit

import numpy as np

from app.config import get_settings
from app.database import Collections, get_sync_db, is_mock_db
from app.retrieval.keyword_search import source_tokens, tokenize_query, _CHUNK_PROJECTION

_lock = RLock()
_cached = None
_MAX_ROWS = 16000
_MAX_AGE = 300


def _copy_value(value):
    """Clone nested MongoDB containers. BSON scalar fields are immutable."""
    if isinstance(value, dict):
        return {k: _copy_value(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_value(v) for v in value]
    return value


class LocalIndex:
    def __init__(self, rows):
        self.rows = rows
        self.text_lower = [(row.get("text") or "").lower() for row in rows]
        self.heading_lower = [(row.get("section_title") or "").lower() for row in rows]
        # Cache only terms from the corpus. Unknown query fragments still use
        # exact substring matching without retaining them after the lookup.
        self.heading_hits = lru_cache(maxsize=512)(self._matching_headings)
        self.postings = defaultdict(dict)
        self.lengths = []
        self.documents = defaultdict(set)
        vectors = defaultdict(list)
        for i, row in enumerate(rows):
            self.documents[row["document_id"]].add(i)
            terms = source_tokens(row.get("section_title") or "", row.get("text") or "")
            self.lengths.append(len(terms))
            for term, freq in Counter(terms).items():
                self.postings[term][i] = freq
            vector = row.pop("embedding", None)
            if vector:
                vectors[len(vector)].append((i, vector))
        self.vectors = {}
        for dimension, items in vectors.items():
            ids, matrix = zip(*items)
            matrix = np.asarray(matrix, dtype=np.float32)
            norms = np.linalg.norm(matrix, axis=1)
            valid = norms > 0
            self.vectors[dimension] = (np.asarray(ids)[valid], matrix[valid], norms[valid])

        # Store only document-side features, bounded per index generation.
        # Restrict caching to modest libraries and avoid holding old indexes.
        self.group = lru_cache(maxsize=12)(self._group) if len(rows) <= 3000 else self._group

    def _matching_headings(self, term):
        return frozenset(i for i, heading in enumerate(self.heading_lower) if term in heading)

    def _group(self, eligible):
        members = set()
        for did in eligible:
            members.update(self.documents.get(did, ()))
        avg = max(1, sum(self.lengths[i] for i in members) / max(1, len(members)))
        factors = {i: 1.5 * (.25 + .75 * self.lengths[i] / avg) for i in members}
        vector_rows = {}
        for dim, (ids, matrix, norms) in self.vectors.items():
            if len(members) < len(ids) // 3 and len(self.rows) <= 3000 and dim <= 512:
                mask = np.isin(ids, list(members))
                vector_rows[dim] = ids[mask], matrix[mask], norms[mask]
        # Reuse document weights for frequent terms within this exact eligibility
        # group. Never cache a question, ranking, or result. Unrecognised tokens
        # bypass the cache, which is discarded with the index revision.
        dense = 180 <= len(members) and len(self.rows) <= 3000

        def weights(term):
            posting = self.postings[term]
            matching = posting.keys() & members
            idf = log(1 + (len(members) - len(matching) + .5) / (len(matching) + .5))
            if dense:
                # Keep the same float64 arithmetic and stable row-order ties.
                values = np.zeros(len(self.rows))
                for i in matching:
                    values[i] = idf * posting[i] * 2.5 / (posting[i] + factors[i])
                return values
            return tuple((i, idf * posting[i] * 2.5 / (posting[i] + factors[i])) for i in matching)

        weighted = lru_cache(maxsize=128)(weights) if len(self.rows) <= 3000 else weights
        return members, weighted, vector_rows, dense

    def lookup(self, eligible, query, embedding, k, keyword, *, for_fusion=False):
        # Scoring owns a top-level copy. Fusion detaches nested data for its
        # finalists, while standalone lookup must return a fully detached row.
        copy_row = dict if for_fusion else _copy_value
        members, weighted, subset, dense = self.group(frozenset(eligible))
        count = len(members)
        if not count:
            return [], []
        vectors, words = [], []
        if embedding and len(embedding) in self.vectors:
            ids, matrix, norms = subset.get(len(embedding), self.vectors[len(embedding)])
            q = np.asarray(embedding, dtype=np.float32)
            length = np.linalg.norm(q)
            if length:
                similarities = np.einsum("ij,j->i", matrix, q / length) / norms
                for pos in np.argsort(-similarities, kind="stable"):
                    i = int(ids[pos])
                    if i in members:
                        candidate = copy_row(self.rows[i])
                        candidate["vector_score"] = float(similarities[pos])
                        vectors.append(candidate)
                        if len(vectors) == k:
                            break
        terms = set(tokenize_query(query)) if keyword else set()
        if terms and dense:
            scores = np.zeros(len(self.rows))
            hits = np.zeros(len(self.rows), dtype=np.int32)
            boosted = set()
            for term in sorted(terms):
                if term in self.postings:
                    contribution = weighted(term)
                    scores += contribution
                    hits += contribution > 0
                    boosted.update(self.heading_hits(term))
                else:
                    boosted.update(self._matching_headings(term))
            scores *= .5 + .5 * hits / len(terms)
            phrase = query.strip().lower()
            if len(phrase) > 5:
                for i in np.flatnonzero(hits):
                    if phrase in self.text_lower[i]:
                        scores[i] *= 1.35
            if boosted:
                scores[list(boosted)] *= 1.2
            for pos in np.argsort(-scores, kind="stable")[:k]:
                i = int(pos)
                if not hits[i]:
                    break
                candidate = copy_row(self.rows[i])
                candidate["keyword_score"] = float(scores[i])
                candidate["token_coverage"] = int(hits[i]) / len(terms)
                words.append(candidate)
        elif terms:
            scores, hits = defaultdict(float), defaultdict(int)
            for term in sorted(terms):
                if term not in self.postings:
                    continue
                for i, contribution in weighted(term):
                    scores[i] += contribution
                    hits[i] += 1
            phrase = query.strip().lower()
            boosted = set()
            unknown = []
            for term in terms:
                if term in self.postings:
                    boosted.update(self.heading_hits(term))
                else:
                    unknown.append(term)
            total = len(terms)
            for i in scores:
                scores[i] *= .5 + .5 * hits[i] / total
                if len(phrase) > 5 and phrase in self.text_lower[i]:
                    scores[i] *= 1.35
                if i in boosted or (unknown and any(t in self.heading_lower[i] for t in unknown)):
                    scores[i] *= 1.2
            for i in sorted(scores, key=lambda n: (-scores[n], n))[:k]:
                candidate = copy_row(self.rows[i])
                candidate["keyword_score"] = scores[i]
                candidate["token_coverage"] = hits[i] / len(terms)
                words.append(candidate)
        return vectors, words


def current_index(documents=None):
    """Validate local revisions once per request, before sharing a read-only index."""
    global _cached
    db = get_sync_db()
    if not is_mock_db() and urlsplit(get_settings().mongodb_uri).hostname not in ("localhost", "127.0.0.1", "::1"):
        return None
    with _lock:
        docs = documents if documents is not None else db[Collections.DOCUMENTS].find({}, {"document_id": 1, "updated_at": 1,
                                                  "search_revision": 1, "index_pending": 1})
        key = (db.client, db.name, tuple((d["_id"], d["document_id"], d.get("updated_at"),
                                          d.get("search_revision"), d.get("index_pending")) for d in docs))
        if not _cached or _cached[0] != key or monotonic() - _cached[1] > _MAX_AGE:
            predicate = {"metadata.chunking_strategy": "structure_aware"}
            collection = db[Collections.CHUNKS]
            if collection.count_documents(predicate, limit=_MAX_ROWS + 1) > _MAX_ROWS:
                return None
            rows = list(collection.find(predicate, {**_CHUNK_PROJECTION, "embedding": 1}).batch_size(1000))
            _cached = key, monotonic(), LocalIndex(rows)
        index = _cached[2]
    return index


def local_lookup(filters, query, embedding, k, keyword, *, for_fusion=False, index_provider=None):
    """Only accelerate local, document-filtered searches. Other predicates stay in Mongo."""
    if set(filters) - {"_eligible", "as_of", "year", "document_id"} or "_eligible" not in filters:
        return None
    index = (index_provider or current_index)()
    if index is None:
        return None
    return index.lookup(filters["_eligible"], query, embedding, k, keyword, for_fusion=for_fusion)
