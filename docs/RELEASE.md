# ReguLens project report and demonstration guide

## Research question

Can a reviewer trace an answer to a page and see which version of a document applied on a particular day? ReguLens combines a searchable local library, a dated relationship graph and a citation verifier. A person still needs to check scope, exceptions, amendments and legal applicability.

## Architecture and data flow

```mermaid
flowchart LR
  UI[Next.js on port 3000] --> API[FastAPI on port 8000]
  API --> Upload[PDF, text or image extraction]
  Upload --> OCR[Tesseract fallback]
  Upload --> Split[Structure-aware chunks]
  OCR --> Split
  Split --> DB[(MongoDB)]
  API --> Query[Ask and Search]
  DB --> Query
  DB --> Review[Versions, duplicates and drift]
  Review --> API
  Query --> API
```

### MongoDB relationships

```mermaid
erDiagram
  DOCUMENTS ||--o{ SECTIONS : contains
  DOCUMENTS ||--o{ CHUNKS : indexes
  DOCUMENTS ||--o{ DOCUMENT_RELATIONSHIPS : source_document_id
  DOCUMENTS ||--o{ DOCUMENT_RELATIONSHIPS : target_document_id
  EVALUATION_CASES ||--o{ EVALUATION_RESULTS : case_id
  QUERY_LOGS }o--o{ CHUNKS : retrieved_chunks
```

The document ID joins a title, file hash and dates to its passages. Each chunk retains its document ID, text, page and vector. A directed relationship carries its type and effective date. Separate duplicate groups and drift reports support review. Query logs can contain sensitive requests and must stay local.

### Retrieval and answer generation

```mermaid
flowchart TD
  A[Question and optional date] --> B[Resolve eligible versions and document scope]
  B --> C[Plan a search for each named source]
  C --> D[Keyword ranking]
  C --> E[Local vector similarity]
  D --> F[Rank fusion and deduplication]
  E --> F
  F --> G[Match actions, deadlines and source passages]
  G --> H{Enough verified evidence?}
  H -->|Yes| I[Answer, linked excerpts and scope notes]
  H -->|No| J[Abstention or explicit partial comparison]
```

Local feature hashing keeps the default workflow offline after installation. Rank fusion combines lexical and vector rankings. The verifier checks chunk identity and exact text. The interface can show a short operative quote and its surrounding verified context. A matching quotation alone cannot establish that the interpretation is correct.

## Five-minute walkthrough

1. Open the dashboard. Check the API status and the eight-document library. Show a document page and explain its issuer, date and binding status.
2. Select the Ombudsman portal example. Open each citation marker and compare the source types. Explain why two matching links do not give a brochure binding authority.
3. Ask “After opening an account, how quickly must the bank upload KYC records to CKYCR?” Read the complete passage. Distinguish the initial registration event from a later change to an existing record.
4. In Relationships, select **Compare Documents** on the reviewed consolidation. Show the older and newer excerpts. The comparison samples at most 80 structured chunks from each document and uses heuristic matching. Verify the originals before relying on any detected change.
5. Resolve the older penal charges circular on 27 and 28 November 2025. Explain the scope note for commercial banks. Distinguish a version change from the commencement dates of individual provisions.
6. Ask “Which Canadian provinces require a permit for a travelling circus?” Check that the system declines to infer a rule from unrelated documents.
7. Open Evaluation. Show the two systems and explain the limits of the metrics below.

## How to interpret the results

### Local release run

| Check | Before the deadline fix | After |
|---|---:|---:|
| Regression checks, three rounds | 900/900 | 900/900 |
| Additional prompts | 11/13 | 13/13 |
| In-memory relationship exercises | 48/48 | 48/48 |
| Verified excerpts on the cited PDF page, first round | 527/527 | 527/527 |
| Mean HTTP response time | 13.67 ms | 12.97 ms |
| Median HTTP response time | 12.77 ms | 12.92 ms |
| 95th percentile HTTP response time | 22.25 ms | 17.50 ms |
| Reference quotation F1 including abstention | 41.30% | 41.30% |

These were sequential runs on one Windows laptop. Hardware and background load affect timings. Each timed request includes local HTTP and JSON parsing and excludes the separate chunk check and browser rendering. The PDF check normalizes punctuation, case and whitespace.

```mermaid
xychart-beta
    title "Local response time (ms)"
    x-axis ["Mean", "Median", "95th percentile"]
    y-axis "Milliseconds" 0 --> 25
    bar [13.67,12.77,22.25]
    line [12.97,12.92,17.50]
```

Bars show the first run. The line shows the release run. In the original evaluation, five of five multi-document cases passed. Precision at K was 72.62%. One reviewed real relationship underlies the real version questions.

### Reproduction

Use the project root and an active Python environment. Start the local app, load the eight verified PDFs and establish the reviewed relationship first. Use new filenames on every run.

```sh
python -m pytest backend/tests -q
python scripts/audit100.py audit.json --seed 936185
python scripts/confirm100.py confirm.json --seed 278357
python scripts/new100.py new.json --seed 480792
python scripts/release_check.py
```

The last command prints the additional cases and returns a failure status for any miss. Test evidence contains source data. Keep the results outside version control.

The 15 development questions measure source retrieval, cross-document coverage, citation matching and token overlap. The reference score uses the selected quotations for answerable questions and checks abstention separately. The 300 regression questions check expected cited phrases, source identity, exclusions and relationships. Repetition measures consistency and response time. Repeating a question never increases the number of distinct cases.

The extra prompts in `scripts/release_check.py` reuse known facts in new wording. The first run scored 11/13. Two errors involving CKYCR motivated a retrieval correction. Subsequent runs are regression results. The synthetic exercises use new in-memory documents and a fixed family of templates. Broader independent evaluation on different regulatory corpora remains open.

## Viva questions

**Why combine retrieval methods?** Keyword matching finds identifiers and exact phrases. Vector similarity supplies another ranking. Fusion lets both rankings contribute without assuming comparable raw scores.

**How do historical queries work?** The system filters documents and relationship edges by the requested date. An amendment can leave a document operative. A replacement can displace it. The graph cannot reconstruct missing historical text.

**What does a perfect citation score establish?** It establishes that the benchmark's source checks passed. It leaves factual completeness and legal interpretation for separate review.

**Why can similarity be low for a useful answer?** The reference uses short summaries while the library contains detailed provisions. Additional language, different terminology and qualifications reduce lexical overlap.

**Why is this a local demo?** There is no per-user authorization. Protect the machine, local database, documents and logs. A shared deployment needs authentication, access control, upload isolation, resource limits, monitoring and retention rules.
