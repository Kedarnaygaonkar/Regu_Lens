"""Regression tests for the version, evidence, ingestion and benchmark fixes."""
from datetime import date, datetime
from pathlib import Path
import hashlib
import json
import sys

from fastapi.testclient import TestClient
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from corpus import checked_documents
from app.config import get_settings
from app.database import reset_clients, get_sync_db
from app.detection.supersession_engine import create_relationship, delete_relationship, resolve_operative_rule
from app.models.relationship import RelationshipType
from app.models.evaluation import average_metric
from app.rag.answer_generator import _lock_citations, AnswerGenerator
from app.evaluation.evaluator import reference_f1


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.main import app
    for k, v in dict(STORAGE_BACKEND="mongomock", UPLOAD_DIR=str(tmp_path),
                     EMBEDDING_PROVIDER="local", LLM_PROVIDER="local_extractive",
                     CITATION_MIN_SCORE="0.22").items():
        monkeypatch.setenv(k, v)
    get_settings.cache_clear()
    reset_clients()
    with TestClient(app) as api:
        yield api
    reset_clients()
    get_settings.cache_clear()


def upload(client, title, text, start="2020-01-01", status="CURRENT"):
    r = client.post("/documents/upload", data={"title": title, "effective_date": start, "status": status},
                    files={"file": ("sample.txt", text.encode(), "text/plain")})
    assert r.status_code == 200, r.text
    return r.json()["document_id"]


@pytest.fixture
def versions(client):
    a = upload(client, "Old", "1 Orchid filing\nThe Orchid reporting deadline is 10 days.")
    b = upload(client, "New", "1 Orchid filing\nThe Orchid reporting deadline is 3 days.", "2024-01-01")
    return a, b


def test_future_and_delete(client, versions):
    a, b = versions
    future = create_relationship(b, a, RelationshipType.SUPERSEDES, effective_from=datetime(2099, 1, 1))
    assert resolve_operative_rule(a)["operative_document_id"] == a
    assert resolve_operative_rule(a, date(2099, 1, 1))["operative_document_id"] == b
    assert client.get("/documents/" + a).json()["status"] == "CURRENT"
    delete_relationship(future.relationship_id)
    amendment = create_relationship(b, a, RelationshipType.AMENDS)
    rel = create_relationship(b, a, RelationshipType.REPLACES)
    assert client.get("/documents/" + a).json()["status"] == "SUPERSEDED"
    delete_relationship(rel.relationship_id)
    assert client.get("/documents/" + a).json()["status"] == "AMENDED"
    delete_relationship(amendment.relationship_id)
    assert get_sync_db().chunks.count_documents({"document_id": a, "document_status": "CURRENT"}) == 2
    assert not get_sync_db().documents.find_one({"document_id": b})["supersedes_document_id"]


@pytest.mark.parametrize("vector", [True, False])
def test_date_filters(client, versions, vector):
    a, b = versions
    create_relationship(b, a, RelationshipType.SUPERSEDES, effective_from=datetime(2024, 1, 1))
    def search(**payload):
        return {i["document_id"] for i in client.post("/search", json={
            "query": "Orchid", "use_hybrid": vector, **payload}).json()["results"]}
    assert search(as_of="2023-12-31") == {a}
    assert search(as_of="2024-01-01") == {b}
    assert search(filters={"year": "2021"}) == {a}
    assert search(include_superseded=True, filters={"to_date": "2023-12-31"}) == {a}
    assert not search(filters={"section_number": "9"})
    assert not search(as_of="2019-01-01")
    assert client.get(f"/relationships/resolve/{a}?as_of=2023-12-31").json()["operative_document_id"] == a


def test_scoped_historical_answer(client, versions):
    a, b = versions
    create_relationship(b, a, RelationshipType.SUPERSEDES, effective_from=datetime(2024, 1, 1))
    def ask(**params):
        return client.post("/ask", json={"question": "What is the Orchid reporting deadline?", **params}).json()
    assert "3 days" in ask()["answer"]
    old = ask(document_id=a, include_superseded=True)
    assert old["status"] == "HISTORICAL" and "10 days" in old["answer"]
    past = ask(as_of="2022-01-01")
    assert "10 days" in past["answer"] and not past["supersession_notes"]
    assert ask(question="Orchid reporting deadline in 2022?")["citations"][0]["document_id"] == a
    assert ask(question="Which moons orbit Jupiter?")["abstained"]
    assert ask(as_of="1990-01-01")["abstained"]
    graph = old["evidence_graph"]
    assert any(e["from"] == "chunk_" + old["citations"][0]["chunk_id"] and e["label"] == "supports"
               for e in graph["edges"])


def test_citation_must_match_entire_quote():
    passage = "Orchid reporting deadline and reporting instructions for trainees are 30 days."
    chunk = {"chunk_id": "c", "document_id": "d", "text": passage, "page_start": 2}
    def lock(text, cid="c", did="d"):
        return _lock_citations([dict(chunk_id=cid, document_id=did, exact_snippet=text)], [chunk], "Orchid")
    assert not lock("Invented")
    assert not lock(passage.replace("30", "3"))
    assert not lock(passage, "fake")
    assert not lock(passage, did="wrong")
    assert lock(passage)[0].page == 2


def test_invalid_model_text_does_not_survive_fallback(client, versions, monkeypatch):
    monkeypatch.setattr(AnswerGenerator, "_call_llm", lambda *args: (
        {"answer": "fabricated", "citations": [{"chunk_id": "lost"}]}, "external"))
    result = client.post("/ask", json={"question": "Orchid reporting deadline?"}).json()
    assert result["citations"] and "fabricated" not in result["answer"]
    assert result["generation_mode"] == "local_extractive_fallback"


def test_duplicate_groups_idempotent(client):
    for i in range(2):
        upload(client, str(i), f"1 Introduction\nDifferent cover page {i}\n2 Orchid Rules\nThe exact same sentence.")
    for _ in range(2):
        assert client.post("/detection/duplicates/run").status_code == 200
    groups = client.get("/detection/duplicates").json()["groups"]
    assert len([g for g in groups if g["similarity_type"] == "EXACT"]) == 1


def test_repeated_section_numbers_and_preamble(client):
    did = upload(client, "Repeated", "Read this first\n1 TITLE\nFirst time\n1 TITLE\nSecond time")
    db = get_sync_db()
    rows = list(db.chunks.find({"document_id": did, "metadata.chunking_strategy": "structure_aware"}))
    assert len({c["section_id"] for c in rows}) == 3
    for c in rows:
        section = db.sections.find_one({"section_id": c["section_id"]})
        assert c["text"] in section["text"]


def test_footnote_location():
    from app.ingestion.pdf_extractor import ExtractedDocument
    from app.ingestion.structure_detector import detect_structure
    from app.ingestion.chunker import structure_aware_chunk
    text = "[PAGE 1]\n1 Title\nExample text\n[PAGE 2]\n* Important footnote"
    sections = detect_structure(ExtractedDocument("test", 2, {}, [], text, "text"))
    chunks = structure_aware_chunk(sections, "a", {"1": "b"})
    assert next(c for c in chunks if c.chunk_type == "footnote").page_number == 2


def test_missing_and_changed_inputs_fail(tmp_path):
    body = b"%PDF-test"
    entry = dict(filename="file.pdf", status="downloaded", local_path="D:/obsolete/file.pdf",
                 sha256=hashlib.sha256(body).hexdigest())
    (tmp_path / "manifest.json").write_text(json.dumps(dict(documents=[entry], downloaded_count=1)))
    with pytest.raises(FileNotFoundError):
        checked_documents(tmp_path)
    (tmp_path / "file.pdf").write_bytes(body)
    assert Path(checked_documents(tmp_path)[0]["local_path"]) == tmp_path / "file.pdf"
    (tmp_path / "file.pdf").write_bytes(body + b"modified")
    with pytest.raises(ValueError):
        checked_documents(tmp_path)


def test_evaluation_exclusions_and_numbers():
    rows = [{"metrics": {"score": 0}}, {"metrics": {"score": 1}, "excluded_metrics": ["score"]}]
    assert average_metric(rows, "score") == 0
    assert reference_f1("3 days", "30 days") < reference_f1("30 days", "30 days") == 1


def test_bad_inputs(client):
    assert client.post("/search", json={"query": "x", "filters": {"year": "wrong"}}).status_code == 422
    assert client.post("/relationships", json={"source_document_id": "a", "target_document_id": "b",
                                               "relationship_type": "AMENDS"}).status_code == 422
    assert client.post("/documents/upload", data={"title": "Bad", "effective_date": "oops"},
                       files={"file": ("bad.txt", b"bad")}).status_code == 422


def test_unsupported_named_subject(client):
    upload(client, "Interest rates", "1 Money markets\nThe Reserve Bank conducted overnight repo operations at a variable rate for the year.")
    response = client.post("/ask", json={"question": "What was the overnight XYZ repo rate?"}).json()
    assert response["abstained"] and not response["citations"]
    assert "XYZ" in response["abstention_reason"]


def test_as_of_multiple_sources(client, versions):
    a, b = versions
    create_relationship(b, a, RelationshipType.SUPERSEDES, effective_from=datetime(2024, 1, 1))
    result = client.post("/ask", json={"question": "Compare Orchid reporting deadline between 2022 and 2025"}).json()
    assert {c["document_id"] for c in result["citations"]} == {a, b}
    assert result["status"] == "HISTORICAL"
    assert result["supersession_notes"][0]["relationship_type"] == "SUPERSEDES"


def test_no_replacement_cycles(client, versions):
    a, b = versions
    create_relationship(b, a, RelationshipType.SUPERSEDES)
    with pytest.raises(ValueError, match="cycle"):
        create_relationship(a, b, RelationshipType.CONSOLIDATES)


def test_baseline_has_no_hardcoded_zero_scores(client):
    from app.evaluation.evaluator import run_naive_rag_evaluation
    from app.models.evaluation import EvaluationCase
    from app.embeddings import get_configured_embedding_provider
    did = upload(client, "Orchid", "The Orchid reporting deadline is three days.")
    case = EvaluationCase(case_id="sample", question_type="SINGLE_DOCUMENT",
                          question="Orchid reporting deadline?", expected_documents=[did],
                          expected_answer="The Orchid reporting deadline is three days.")
    result = run_naive_rag_evaluation(case, get_configured_embedding_provider())
    assert result.metrics.citation_accuracy == result.metrics.groundedness == 1
    assert "supersession_accuracy" in result.excluded_metrics


def test_named_subject_below_fourth_result():
    from app.rag.answer_generator import _local_extractive_answer
    question = "Which OVDs are used for periodic KYC checks?"
    hits = [(0.9 - i / 10, dict(chunk_id=str(i), document_id="bank", text="Periodic KYC checks."))
            for i in range(4)]
    hits.append((0.4, dict(chunk_id="fifth", document_id="bank",
                           text="Periodic KYC checks. " * 30 + "The bank verifies the OVD at renewal.")))
    result = _local_extractive_answer(question, hits, [], 0.22)
    assert len(result["citations"]) == 4
    assert any("OVD" in c["exact_snippet"] for c in result["citations"])


def test_two_named_sources_and_scope(client):
    a = upload(client, "Juniper Handbook", "Juniper reporting deadlines require monthly returns within ten days.")
    b = upload(client, "Cobalt Handbook", "Cobalt reporting deadlines require monthly returns within twenty days.")
    upload(client, "Other", "Other reporting deadlines require monthly returns within sixty days.")
    q = "Compare Juniper Handbook with Cobalt Handbook on reporting deadlines."
    result = client.post("/ask", json={"question": q}).json()
    assert {c["document_id"] for c in result["citations"]} == {a, b}
    scoped = client.post("/ask", json={"question": q, "document_id": a}).json()
    assert {c["document_id"] for c in scoped["citations"]} == {a}


def test_version_retrieval_covers_endpoints_and_respects_as_of(client):
    a = upload(client, "Juniper Filing", "Juniper filing requires quarterly returns within ten days.")
    b = upload(client, "Cobalt Filing", "Cobalt filing requires quarterly returns within eight days.", "2025-01-01")
    create_relationship(b, a, RelationshipType.REPLACES, effective_from=datetime(2025, 1, 1),
                        metadata={"scope": "Local offices only."})
    upload(client, "Distractor", "Quarterly returns for Juniper Filing replace outdated schedules.")
    q = "Which replaces Juniper Filing for quarterly returns?"
    result = client.post("/ask", json={"question": q, "include_superseded": True}).json()
    assert {c["document_id"] for c in result["citations"]} == {a, b}
    assert "Local offices only." in result["answer"]
    assert client.get("/relationships/resolve/"+a).json()["scope_notes"] == ["Local offices only."]
    past = client.post("/ask", json={"question": q, "as_of": "2024-01-01", "include_superseded": True}).json()
    assert not past["supersession_notes"] and "Cobalt" not in past["answer"]
    default = client.post("/ask", json={"question": q}).json()
    assert {c["document_id"] for c in default["citations"]} == {b}


@pytest.mark.parametrize("verb,kind", [("supersedes", "SUPERSEDES"), ("does not supersede", "REFERENCES"),
                                      ("cites", "REFERENCES"), ("partially amends", "PARTIALLY_AMENDS")])
def test_identifier_scan_full_passages_and_repeat(client, verb, kind):
    a = upload(client, "Early notice", "Reporting terms for the original year.")
    db = get_sync_db()
    db.documents.update_one({"document_id": a}, {"$set": {"version": "AB/2022/79"}})
    b = upload(client, "Later notice", "Later terms for the reporting year.", "2025-01-01")
    for i in range(12):
        db.chunks.insert_one({"document_id": b, "chunk_id": "extra"+str(i), "hash": str(i),
                              "text": "Preface" if i < 11 else "This notice "+verb+" circular AB/2022/ 79.",
                              "metadata": {"chunking_strategy": "structure_aware"}})
    data = client.post("/relationships/auto-detect").json()
    assert data["links_processed"] == 1 and data["reviewed_links"] == 0
    assert data["links"][0]["relationship_type"] == kind
    assert data["links"][0]["metadata"]["chunk_id"] == "extra11"
    assert client.post("/relationships/auto-detect").json()["links_processed"] == 0


def test_no_title_only_relationship(client):
    upload(client, "Responsible Business Conduct", "No external identifiers here.")
    upload(client, "Penal Charges", "Different text with a similar topic.")
    assert client.post("/relationships/auto-detect").json()["links_processed"] == 0


def test_filter_unrelated_notes_on_abstention(client, versions):
    a, b = versions
    create_relationship(b, a, RelationshipType.CONSOLIDATES)
    response = client.post("/ask", json={"question": "What is the XYZ filing deadline?"}).json()
    assert response["abstained"] and not response["supersession_notes"]


def test_index_refresh_and_isolation(client, versions):
    from app.retrieval import local_index as idx
    a, b = versions
    def lookup(ids):
        return idx.local_lookup({"_eligible": ids}, "Orchid", [], 10, True)[1]
    rows = lookup([a])
    original = idx._cached[2]
    rows[0]["text"] = "modified"
    assert "10 days" in lookup([a])[0]["text"]
    assert {r["document_id"] for r in lookup([b])} == {b}
    assert idx._cached[2] is original
    assert idx.local_lookup({"_eligible": [a], "page": 1}, "Orchid", [], 10, True) is None
    c = upload(client, "Third", "Orchid reports must arrive within six weeks.")
    assert lookup([c])[0]["document_id"] == c
    assert idx._cached[2] is not original


def test_effective_lineage(client, versions):
    from app.rag.answer_generator import _build_supersession_context
    a, b = versions
    c = upload(client, "Last", "Orchid filing deadline is 2 days.", "2025-01-01")
    create_relationship(b, a, RelationshipType.REPLACES, effective_from=datetime(2024, 1, 1))
    create_relationship(c, b, RelationshipType.SUPERSEDES, effective_from=datetime(2025, 1, 1))
    def edges(doc, day):
        notes = _build_supersession_context([{"document_id": doc}], day, True)[1]
        return {(n.source_document_id, n.target_document_id) for n in notes}
    assert edges(b, date(2024, 12, 31)) == {(b, a)}
    assert edges(c, date(2025, 1, 1)) == {(b, a), (c, b)}


def test_separate_clause_facts(client):
    a = upload(client, "Violet Trading Manual", "Parcel inspection must finish within 17 hours.")
    b = upload(client, "Saffron Trading Manual", "Archive retention must last 13 years.")
    upload(client, "Other Trading Manual", "Parcel inspection and archive retention require 21 days.")
    q = "Under Violet Trading Manual how long does parcel inspection take; under Saffron Trading Manual how long is archive retention?"
    result = client.post("/ask", json={"question": q}).json()
    quotes = {c["document_id"]: c["exact_snippet"] for c in result["citations"]}
    assert set(quotes) == {a, b}
    assert "17 hours" in quotes[a] and "13 years" in quotes[b]


def test_identical_rules_still_need_both_citations(client):
    fact = "All delivery requests must be confirmed within twelve hours."
    a = upload(client, "Coral Parcel Policy", fact + " Use a red label.")
    b = upload(client, "Indigo Parcel Policy", fact + " Use a blue label.")
    result = client.post("/ask", json={"question": "Compare Coral Parcel Policy and Indigo Parcel Policy on delivery requests."}).json()
    assert {c["document_id"] for c in result["citations"] if fact in c["exact_snippet"]} == {a, b}


@pytest.mark.parametrize("join", ["with", "versus", "against", ";"])
def test_compound_source_topics(join):
    from app.rag.source_planner import _parts
    pieces = _parts(f"Compare Alpha Manual on domestic and international shipments {join} "
                    "Beta Policy on fees and interest", ["alpha manual", "beta policy"])
    assert len(pieces) == 2
    assert "domestic and international shipments" in pieces[0]
    assert "fees and interest" in pieces[1]


def test_retention_vs_reporting(client):
    a = upload(client, "Orchid Records Policy",
               "The bank shall update records within seven days. "
               "The bank shall maintain records of domestic and international transfers "
               "for at least six years from the date of transfer; (2) " + "Further conditions apply. " * 15)
    b = upload(client, "Azure Officer Manual", "Maximum tenure including extension shall not exceed four years.")
    q = ("Compare Orchid Records Policy on retention period for records of domestic and international "
         "transfers with Azure Officer Manual on maximum tenure including extension.")
    result = client.post("/ask", json={"question": q}).json()
    quotes = {c["document_id"]: c["exact_snippet"] for c in result["citations"]}
    assert "six years" in quotes[a] and "seven days" not in quotes[a]
    assert "four years" in quotes[b]


def test_inflected_verb_and_competing_deadlines(client):
    doc = upload(client, "Copper Employment Code",
                 "The authority shall appoint a new officer within two months from the date of a vacancy. "
                 "The authority shall report a vacancy within four days.")
    response = client.post("/ask", json={"question":
        "Under Copper Employment Code what is the deadline for appointing an officer after a vacancy?"}).json()
    assert response["citations"][0]["document_id"] == doc
    assert "two months" in response["citations"][0]["exact_snippet"]


def test_reporting_form_with_unrelated_tenure(client):
    doc = upload(client, "Cedar Officer Manual",
                 "The reporting relationship for the officer lasts three years. "
                 "17. Reporting appointments. Officers must report an appointment within four working days "
                 "of appointment in the following format: 1. Name of the officer 2. Contact Address "
                 + "3. Previous office and employment history " * 25)
    result = client.post("/ask", json={"question":
        "Under Cedar Officer Manual what is the time allowed for reporting an appointment?"}).json()
    first = result["citations"][0]
    assert first["document_id"] == doc
    assert "within four working days" in first["exact_snippet"]
    assert "employment history" not in first["exact_snippet"]


def test_fused_metadata_isolation(client, versions):
    from app.retrieval.hybrid_retriever import hybrid_retrieve
    def search():
        return hybrid_retrieve("Orchid", [], filters={"document_id": versions[0]})[0]
    row = search()
    row["metadata"]["modified"] = True
    assert "modified" not in search()["metadata"]


def test_snapshot_scope_and_refresh(client, versions, monkeypatch):
    import app.rag.answer_generator as generator
    original = generator.version_snapshot
    calls = []
    def count(day=None, **kwargs):
        calls.append(day)
        return original(day, **kwargs)
    monkeypatch.setattr(generator, "version_snapshot", count)
    a, b = versions
    body = {"question": "What is the Orchid reporting deadline?", "as_of": "2024-09-01"}
    assert client.post("/ask", json=body).status_code == 200
    assert len(calls) == 1
    create_relationship(b, a, RelationshipType.REPLACES, effective_from=datetime(2024, 2, 1))
    result = client.post("/ask", json=body).json()
    assert len(calls) == 2
    assert {c["document_id"] for c in result["citations"]} == {b}


@pytest.fixture
def authority_pair(client):
    docs = get_sync_db().documents
    one = upload(client, "Juniper handbook", "Never disclose shipment details to unknown callers.")
    two = upload(client, "Birch instructions", "The carrier shall not disclose shipment details without permission.", "2023-01-01")
    for did, year, kind, role in [(one, 2020, "brochure", "non_binding_guidance"), (two, 2023, "policy", "binding")]:
        docs.update_one({"document_id": did}, {"$set": dict(source_type=kind, binding_status=role,
                                                            publication_date=datetime(year, 1, 1))})
    return one, two, "Which prevails between a non-binding 2020 brochure and a binding 2023 policy saying 'shall not'?"


def test_authority_comparison(client, authority_pair):
    a, b, q = authority_pair
    response = client.post("/ask", json={"question": q}).json()
    assert {c["document_id"] for c in response["citations"]} == {a, b}
    assert "binding requirement governs" in response["answer"]
    assert not response["supersession_notes"]
    assert response["status"] == "REVIEW_REQUIRED"


def test_authority_requires_both_sources(client, authority_pair):
    a, b, q = authority_pair
    for payload in ({"question": q, "as_of": "2021-01-01"},
                    {"question": q.replace("2020", "2018")},
                    {"question": q.replace("shall not", "must not")}):
        result = client.post("/ask", json=payload).json()
        assert result["abstained"] and not result["citations"]
    result = client.post("/ask", json={"question": q, "document_id": a}).json()
    assert all(c["document_id"] == a for c in result["citations"])
    assert "binding requirement governs" not in result["answer"]


def test_not_only_is_not_a_prohibition(client, authority_pair):
    _, b, q = authority_pair
    get_sync_db().chunks.update_many({"document_id": b}, {"$set": {
        "text": "The carrier shall not only record shipment details but also notify the sender."}})
    result = client.post("/ask", json={"question": q}).json()
    assert result["abstained"] and not result["citations"]


def test_contact_lookup_corroboration_and_scope(client):
    a = upload(client, "Amber Service Manual",
               "The claims portal URL is https://claims.example.org/ for all customers.")
    b = upload(client, "Ivory Service Guide",
               "Claims portal https://claims.example.org. Use https:// as a secure protocol.")
    upload(client, "Other Service Manual", "The claims portal URL is https://other.example.org/")
    payload = dict(question="Cite the claims portal URL in Amber Service Manual or Ivory Service Guide.",
                   use_cross_document_reasoning=False)
    result = client.post("/ask", json=payload).json()
    assert {c["document_id"] for c in result["citations"]} == {a, b}
    assert all("https://claims.example.org" in c["exact_snippet"] for c in result["citations"])
    scoped = client.post("/ask", json=dict(payload, document_id=a)).json()
    assert {c["document_id"] for c in scoped["citations"]} == {a}


def test_incomplete_scheme_is_not_an_address(client):
    doc = upload(client, "Teal Service Manual", "The claims portal URL should start with https:// for security.")
    result = client.post("/ask", json={"question": "Cite the claims portal URL.", "document_id": doc}).json()
    assert result["abstained"] and not result["citations"]


def test_table_ranges_preserve_complete_rows():
    from app.rag.answer_generator import _matching_table_rows
    text = ("Notice | Cost\n--- | ---\nWithin two days | No fee\n"
            "Within three to five days | Lower of fee or actual cost\nAfter six days | Full cost")
    row = {"document_id": "d", "chunk_id": "c", "chunk_type": "table", "text": text}
    q = "According to the table, what is the cost within two days versus three to five days?"
    answer = _matching_table_rows(q, [(0.81, row)], .22)
    assert answer["citations"][0]["exact_snippet"] == "\n".join(text.splitlines()[2:4])
    assert _matching_table_rows(q, [(0.1, row)], .22) is None
    assert _matching_table_rows("What is the cost within two days?", [(0.81, row)], .22) is None


def test_render_summary_preserves_ranges_and_conditions():
    from app.rag.synthesis import _render
    raw = ("Review at least once in every three years for high-risk customers and "
           "once in every six years for low risk customers from initial registration.")
    result = _render(raw)
    assert "three years" in result and "six years" in result
    assert "at least" in result and "from initial registration" in result
    assert "unless" in _render("Payments shall stop unless the exception applies.")


def test_synthesis_shared_portal_and_distinct_paths():
    from app.rag.synthesis import synthesize
    from types import SimpleNamespace
    def cite(n):
        return SimpleNamespace(exact_snippet="Portal https://claims.example.org/"+n,
                               document_id=n, title="Rules", document_status="CURRENT", binding_status="binding")
    same = synthesize("What is the URL?", [cite("a"), cite("a")], [])
    assert same.count("https://") == 1 and "[E1] [E2]" in same
    separate = synthesize("What is the URL?", [cite("a"), cite("b")], [])
    assert separate.count("https://") == 2


def test_synthesis_keeps_conditional_deadline_and_sources():
    from app.rag.synthesis import synthesize
    from types import SimpleNamespace
    raw = "The officer shall report within five days of receipt unless an exemption applies."
    c = SimpleNamespace(exact_snippet=raw, document_id="example", title="Rules",
                        document_status="CURRENT", binding_status="binding")
    assert synthesize("When?", [c], []) == raw + " [E1]"
    assert c.exact_snippet == raw


def test_quote_focus_preserves_gloss_and_conditions():
    from types import SimpleNamespace
    from app.rag.synthesis import focus_quotes
    text = "There shall be no capitalisation of additional charges, i.e., no further interest computed on such charges."
    for question, full in [
        ("Can banks capitalise additional charges?", False),
        ("Is further interest computed on the charges?", True),
        ("Compare charges with the previous version", True),
        ("Cite the exact clause on additional charges", True),
    ]:
        c = SimpleNamespace(exact_snippet=text, text_excerpt=text, claim_supported=text)
        focus_quotes(question, [c])
        assert c.text_excerpt == c.claim_supported == text
        assert c.exact_snippet == (text if full else text.split(",")[0])
    conditional = text + " Except where another instrument applies."
    c = SimpleNamespace(exact_snippet=conditional)
    focus_quotes("Can banks capitalise charges?", [c])
    assert c.exact_snippet == conditional


def test_local_index_membership_and_stable_ties():
    from app.retrieval.local_index import LocalIndex
    index = LocalIndex([dict(document_id=str(i % 5), chunk_id=str(i), text="sample levy",
                             embedding=[1., 0.]) for i in range(20)])
    for group in [{"3"}, {"1", "4"}, {"3"}, set()]:
        vec, kw = index.lookup(group, "levy", [1., 0.], 20, True)
        expected = [str(i) for i in range(20) if str(i % 5) in group]
        for rows in [vec, kw]:
            assert [r["chunk_id"] for r in rows] == expected


def test_browser_and_request_boundaries(client):
    assert client.get("/health", headers={"host": "example.invalid"}).status_code == 400
    assert client.post("/ask", headers={"origin": "https://example.invalid"}).status_code == 403
    assert client.post("/ask", headers={"content-length": "2000000"}).status_code == 413
    assert client.post("/ask", json={"question": "a" * 4097}).status_code == 422
    assert client.post("/documents/upload", data={"title": "Example", "source_url": "file:///tmp/doc"},
                       files={"file": ("sample.txt", b"Example")}).status_code == 422
    assert client.get("/documents", params={"issuer": "["}).status_code == 200
    assert client.options("/ask", headers={"Origin": "http://localhost:3000",
                          "Access-Control-Request-Method": "POST"}).status_code == 200
    assert client.get("/relationships/compare?source_id=a&target_id=a").status_code == 400
    assert client.get("/relationships/compare?source_id=a&target_id=b").status_code == 404


def test_workspace_original_and_private_activity(client, tmp_path):
    db = get_sync_db()
    data = b"%PDF-1.4\\n"
    path = tmp_path / "record.pdf"
    path.write_bytes(data)
    db.documents.insert_one({"document_id": "demo", "file_path": str(path),
                             "content_hash": hashlib.sha256(data).hexdigest()})
    uri = "/documents/demo/original"
    assert client.get(uri).content == data
    path.write_bytes(data + b"changed")
    assert client.get(uri).status_code == 409
    db.documents.update_one({}, {"$set": {"file_path": __file__}})
    assert client.get(uri).status_code == 404
    assert client.get("/documents/missing/original").status_code == 404
    assert client.get("/workspace/activity").json()["p95"] is None
    db.query_logs.insert_many([{"latency": i, "query": "private", "abstained": i == 99}
                               for i in range(101)])
    report = client.get("/workspace/activity").json()
    assert (report["requests"], report["median"], report["p95"], report["abstained"]) == (100, 50.5, 95, 1)
    assert "private" not in str(report)


def test_topics_are_page_backed_and_do_not_create_version_edges(client):
    db = get_sync_db()
    for doc, text in [("a", "Check KYC and KYC"), ("b", "Know your customer procedures"),
                      ("c", "unrelated"), ("d", "KYCx")]:
        db.documents.insert_one({"document_id": doc})
        db.chunks.insert_one({"document_id": doc, "text": text, "page_start": 4, "chunk_id": doc})
    db.chunks.insert_one({"document_id":"c", "text":"KYC", "page_start":3,
                          "chunk_type":"reference", "chunk_id":"generated"})
    edge, = client.get("/workspace/topics").json()["edges"]
    assert edge["relationship_type"] == "SHARED_TOPIC"
    match, = edge["matches"]
    assert match["topic"] == "kyc"
    assert [(q["document_id"], q["page"]) for q in match["quotes"]] == [("a",4),("b",4)]
    assert db.document_relationships.count_documents({}) == 0


def test_citation_dates_keep_qualifications():
    from types import SimpleNamespace
    from app.rag.synthesis import focus_commencement
    raw = "Except for renewals, the rules shall come into effect from May 1, 2025."
    citation = SimpleNamespace(exact_snippet=raw)
    focus_commencement("When does the successor apply?", [citation])
    assert citation.exact_snippet == raw


def test_named_direction_is_a_mention_only(client):
    db = get_sync_db()
    db.documents.insert_many([{"document_id":"src"}, {"document_id":"dest",
        "title":"RBI Master Direction — Customer Records"}])
    db.chunks.insert_one({"chunk_id":"m", "document_id":"src", "page_start":2,
        "text":"Reserve Bank of India (Commercial Banks – Customer Records) Directions, 2025"})
    mention, = client.get("/workspace/topics").json()["mentions"]
    assert mention["target_document_id"] == "dest"
    assert mention["mention"]["page"] == 2
    assert client.get("/relationships").json()["relationships"] == []


def test_followup_scoped_and_verbatim():
    from types import SimpleNamespace
    from app.rag.facets import additional_evidence
    from app.retrieval.local_index import LocalIndex
    source = SimpleNamespace(document_id="guide", binding_status="non_binding_guidance",
                             document_status="CURRENT", text_excerpt="Beware of KYC messages.")
    words = "Never click on links sent through SMS / emails or reply to promotional SMS / emails."
    rows = [dict(chunk_id=str(i), document_id=doc, text=text, chunk_type=kind)
            for i, (doc, text, kind) in enumerate([
                ("other", "Never share OTP with anyone.", "content"),
                ("guide", "Never share OTP with anyone.", "reference"),
                ("guide", words, "content")])]
    index = LocalIndex(rows)
    matches = list(additional_evidence("Compare KYC scam warnings", [source], lambda: index, {}))
    assert len(matches) == 1
    row, quote = matches[0]
    assert row["document_id"] == "guide" and quote == words
    assert not list(additional_evidence("How long is the deadline?", [source], lambda: index, {}))
    assert not list(additional_evidence("Compare KYC scam warnings", [source], lambda: None, {}))


def test_shared_service_highlight_keeps_full_quotes():
    from types import SimpleNamespace
    from app.rag.synthesis import focus_quotes, synthesize
    url = "https://claims.example.org"
    def make():
        return [SimpleNamespace(exact_snippet=s, text_excerpt=s) for s in
                ("Claims Management System portal (" + url + ")", "Claims " + url)]
    items = make()
    assert "Claims Management System portal" in synthesize("Portal URL?", items, [])
    focus_quotes("Portal URL?", items)
    assert [c.exact_snippet for c in items] == ["Claims Management System portal", url]
    assert all(url in c.text_excerpt for c in items)
    items = make()
    focus_quotes("Show both portal URLs", items)
    assert all(url in c.exact_snippet for c in items)


def test_schedule_and_scope_cover_distinct_acronyms():
    from app.rag.answer_generator import _focused_extracts
    text = ("The KFS shall also include the APR and payment schedule. "
            "The following instructions shall be applicable in all new retail and MSME term loans "
            "sanctioned on or after October 1, 2024.")
    chunk = dict(document_id="d", chunk_id="c", text=text)
    result = _focused_extracts("What details does the KFS and APR schedule include for retail and MSME term loans?",
                               [(0.9, chunk)], 0.22, [])
    assert len(result["citations"]) == 2
    assert all(c["exact_snippet"] in text for c in result["citations"])


def test_authority_pairs_preserve_ties_and_disjoint_fallback():
    from app.rag.authority import _candidate_pairs
    advice = [({}, "first", {"shipment"}), ({}, "next", {"account"})]
    rules = [({}, "r1", {"shipment"}), ({}, "r2", {"shipment", "account"})]
    assert list(_candidate_pairs(advice, rules)) == [
        (advice[0], rules[0]), (advice[0], rules[1]), (advice[1], rules[1])]
    other = [({}, "x", {"different"})]
    assert list(_candidate_pairs(advice, other)) == [(advice[1], other[0])]


def test_item_citations_preserve_scope_and_reject_partial_lists():
    from app.rag.synthesis import definition_schedule
    from app.models.query import Citation
    def citation(text):
        return Citation(document_id="d", title="Test", document_status="CURRENT",
                        exact_snippet=text, claim_supported=text, text_excerpt=text)
    schedule = citation("The bank shall carry out periodic updation at least once in every two years "
                        "for high-risk customers and once in every 10 years for low-risk customers "
                        "from the date of opening of the account / last KYC updation.")
    definition = citation("Officially Valid Document (OVD) means the passport, the driving licence.")
    q = "Which OVDs and periodic review intervals apply?"
    text, rows = definition_schedule(q, [definition, schedule])
    assert len(rows) == 4 and "at least once" in text and "last KYC updation" in text
    assert all(r.exact_snippet in r.claim_supported in r.text_excerpt for r in rows)
    assert definition_schedule(q + " Exact wording please", [definition, schedule]) is None
    conditional = citation(definition.exact_snippet + " Subject to further checks.")
    assert definition_schedule(q, [schedule, conditional]) is None


def test_contact_summary_preserves_scope_and_handles_issuer_disagreement():
    from types import SimpleNamespace
    from app.rag.synthesis import synthesize
    url = "https://claims.example.org"
    refs = [SimpleNamespace(exact_snippet="Claims Management System portal " + url,
                            issuer="Reserve Bank of India"),
            SimpleNamespace(exact_snippet=url, issuer="Reserve Bank of India")]
    answer = synthesize("Which portal URL?", refs, ["As of 2024-01-01"])
    assert "RBI Claims Management System" in answer and "As of 2024-01-01" in answer
    assert "[E1]" in answer and "[E2]" in answer
    refs[1].issuer = "Other"
    assert "RBI" not in synthesize("Which portal URL?", refs, [])


def test_authority_summary_preserves_ambiguity_and_all_references():
    from types import SimpleNamespace
    from app.rag.synthesis import authority_summary
    rule = SimpleNamespace(binding_status="binding", source_type="policy")
    guidance = SimpleNamespace(binding_status="non_binding_guidance", source_type="brochure")
    answer = authority_summary([rule, guidance, rule], True)
    assert "Multiple documents" in answer and "binding policies" in answer
    assert all(answer.count(f"[E{i}]") == 1 for i in range(1,4))


def test_heading_boost_preserves_substrings_and_scope():
    from app.retrieval.local_index import LocalIndex
    index = LocalIndex([dict(chunk_id=str(i), document_id=str(i), text="bank filing",
                             section_title=heading)
                        for i, heading in enumerate(["Outside", "Foreclosure"])])
    for _ in range(2):
        _, hits = index.lookup(["0", "1"], "bank forecl", [], 2, True)
        assert hits[0]["chunk_id"] == "1"
        assert hits[0]["keyword_score"] == pytest.approx(1.2 * hits[1]["keyword_score"])
    assert index.heading_hits.cache_info().currsize == 1
    assert index.lookup(["0"], "bank forecl", [], 2, True)[1][0]["chunk_id"] == "0"


def test_kfs_template_patterns_exclude_worked_values():
    from types import SimpleNamespace
    import re
    from app.rag.facets import _facets

    source = SimpleNamespace(binding_status="binding", text_excerpt="KFS disclosure")
    patterns = dict(_facets("What KFS disclosure fields are required?", source))
    amount = patterns["sanctioned loan amount"]
    assert re.search(amount, "2 Sanctioned Loan amount (in Rupees)")
    assert not re.search(amount, "2 Sanctioned Loan amount (in Rupees) 20000")
    assert not list(_facets("KFS disclosure date only", source))


def test_corpus_token_reuse_preserves_query_tokenization():
    from app.retrieval.keyword_search import source_tokens, tokenize_query

    text = "KYC updates in 2024-25, KYC and risk"
    assert source_tokens("Policy", text) == tuple(tokenize_query("Policy " + text))
    assert source_tokens("Policy", text) is source_tokens("Policy", text)


def test_verify_post_synthesis_source_identity_and_numbers():
    from app.models.query import Citation
    from app.rag.verified import verified, restore

    def example(key, text):
        return Citation(document_id=key, chunk_id=key, title="Rule", page=1,
                        exact_snippet=text, text_excerpt=text, claim_supported=text)
    a, b = example("a", "Every two years"), example("b", "Every 10 years")
    locked = [(c.model_copy(), c.text_excerpt) for c in (a, b)]
    good = "Every 2 years [E1]\nEvery 10 years [E2]"
    assert verified(good, [a, b], locked)
    assert not verified(good.replace("2 years", "10 years"), [a, b], locked)
    assert not verified(good.replace("[E1]", "[E3]"), [a, b], locked)
    assert not verified(good, [a, b.model_copy(update={"page": 3})], locked)
    a.exact_snippet = "Never"
    assert not verified(good, [a, b], locked)
    text, refs = restore(locked, ["Review required"])
    assert "Never" not in text and refs[0].exact_snippet == "Every two years"


def test_liability_followup_preserves_full_table_and_distinct_caps():
    from app.models.query import Citation
    from app.rag.synthesis import synthesize
    from app.rag.verified import verified

    def example(key, text):
        return Citation(document_id="bank", chunk_id=key, title="Rule", page=1,
                        binding_status="binding", document_status="CURRENT",
                        exact_snippet=text, text_excerpt=text, claim_supported=text)
    rows = [example("rule", "Within three working days | Zero liability Within four to seven working days | The transaction value or the amount mentioned in Table 1, whichever is lower"),
            example("table", "Type of Account | Maximum liability (₹) --- | --- • Savings | 2,000 • Other | 7,500")]
    locked = [(c.model_copy(), c.text_excerpt) for c in rows]
    answer = synthesize("Customer liability?", rows, [])
    assert verified(answer, rows, locked)
    assert "lower" in answer and "₹7,500" in answer
    assert rows[1].exact_snippet == "2,000" and "Other" in rows[1].text_excerpt


def test_deadline_origin_is_specific_to_the_requested_event():
    from app.rag.answer_generator import _clock_origin
    question = "How long from date of issuance?"
    assert _clock_origin(question, "30 days from the date of issuance.")
    assert not _clock_origin(question, "Seven days from the date of seeking consent.")


def test_dense_search_preserves_sparse_order_and_eligibility():
    from app.retrieval.local_index import LocalIndex
    rows = [dict(document_id="eligible", chunk_id=i, section_title="card fees" if i % 3 else "cards",
                 text="card fees policy" if i % 2 else "card use") for i in range(180)]
    rows.append(dict(document_id="excluded", chunk_id=180, text="card fees policy"))
    dense = LocalIndex(rows)
    sparse = LocalIndex(rows[:179])
    for question in ["card fees", "card fees zzz", "missing"]:
        def lookup(index):
            return index.lookup(["eligible"], question, [], 25, True)[1]
        a, b = lookup(dense), lookup(sparse)
        assert [(x["chunk_id"], x["token_coverage"]) for x in a] == [
            (x["chunk_id"], x["token_coverage"]) for x in b]
        assert all(x["document_id"] == "eligible" for x in a)
