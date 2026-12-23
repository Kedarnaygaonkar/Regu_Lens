# ReguLens

ReguLens retrieves passages from a local library of financial documents. It tracks versions, groups similar text and flags possible mismatches between guidance and binding sources. A reviewer must check the original page and the dates. A text match cannot establish legal applicability.

See the [release report, architecture, benchmark and demo](docs/RELEASE.md) and [security limits](SECURITY.md). Older documents and exports describe earlier builds.

## This laptop

Double-click `Start-ReguLens.cmd` in the project folder. It checks for the project's own running services, starts missing ones and opens http://127.0.0.1:3000. The API documentation is at http://127.0.0.1:8000/docs. The launcher uses local feature hashing, extractive answers, and MongoDB on 127.0.0.1 port 27187. The portable MongoDB, Tesseract, database, uploads, process IDs and logs live in the ignored `.runtime` directory. Keep that folder to preserve the library. The launcher expects the local Python environment and production build prepared on this machine. No automatic startup task is installed.

## Fresh checkout

Use Python 3.11, Node 22, and MongoDB or in-memory storage. The versions tested here are in the lockfile and backend requirements. In a Python virtual environment at the repository root, use these commands.

~~~sh
python -m pip install -r backend/requirements.txt
python scripts/fetch_rbi_sebi_corpus.py
python scripts/fetch_rbi_sebi_corpus.py --verify
~~~

The default library contains eight pinned documents. Three recovered PDFs are stored separately in data/supplemental so comparison scores use the original eight. Fetch or check the archive with the same script and the --supplemental flag. The archive has no automatic effect on live search. Verify applicability and dates before choosing to import archival documents. The downloader records unavailable entries. It rejects changes to pinned inputs. PDF files are ignored by Git. Use the correct local Tesseract executable for English OCR. Set TESSERACT_CMD when it is outside PATH.

Copy `.env.example` to `.env` if overriding configuration. The normal database default is MongoDB on 127.0.0.1 port 27017. For a temporary demonstration choose STORAGE_BACKEND=mongomock. This database lives only inside the server process. External model services are optional. Configuring a remote provider can send text to that provider. Keep model names compatible with the selected service and re-embed data before switching vector models.

~~~sh
python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
~~~

In another terminal at repository root, upload the verified documents to the running server, then build the Next.js 16 frontend.

~~~sh
python scripts/ingest_official_rbi_docs.py --api-url http://127.0.0.1:8000/documents/upload
cd frontend
npm ci
npm run lint
npm run build
npm start -- --hostname 127.0.0.1
~~~

Open the Evaluation page to seed questions in the running database. The CLI option `--direct` and `scripts/seed_evaluation.py` are for a separately configured persistent database. The app uses PyMongo and regular indexes. To print optional Atlas templates for your indexed vector size, run `python scripts/setup_mongo_indexes.py` in the same database environment. Atlas Search indexes must be deployed separately. The fallback uses local BM25 and cosine similarity.

For Docker, run `docker compose up --build` with a working Docker engine. Compose provides a separate MongoDB volume, frontend and API. Upload documents after startup. The Compose volumes are independent from the portable Windows database. The app is for local use and has no per-user access control.

## Version and evidence behavior

- A link points from the newer or modifying source to its target. Full replacement takes precedence over amendments. An amendment is reported as an additional document. ReguLens does not merge individual clauses into new statutory text.
- The As of control accepts a calendar date. Historical selection uses effective dates, falling back to publication dates. Undated documents are excluded from explicitly dated queries. A year is interpreted at December 31. Include superseded permits older versions within that date constraint.
- Search returns passages. Ask displays verified extracts with source status. The optional model paths select quotations. Unverified model prose is discarded. A high evidence match measures relevance, not correctness.
- The drift detector covers six configured topics. Treat its findings and similarity groups as review candidates.
- Run tests with `python -m pytest backend/tests -q`. The optional image OCR test requires Tesseract.
- Run `python scripts/run_evaluation_benchmark.py` and `python scripts/run_scalability_benchmark.py` to regenerate comparisons in data/exports. These commands use in-memory storage. The evaluation runs the same relationship scan as the Relationships page. It reports how many links came from the reviewed catalogue.
- The 15 cases compare structure-aware hybrid search with fixed-window vector search. Both return source-checked excerpts. Version 2 measures reference token F1 or expected abstention, quote fidelity, verified source coverage, and applicable version-link and multiple-source coverage. These proxies are not expert grading. Values before the metric change are not comparable.
- The scale test repeats the verified sources at 1×, 5× and 10× with parsing outside the timer and OCR off. Its memory figure is the higher of two RSS samples. The saved five-document audit and Word guides are historical snapshots and can differ from the live application.

## Comparing documents

Name the documents and the issue in Ask. For example, compare Juniper Handbook with Cobalt Handbook on reporting deadlines after uploading those documents. For a historical comparison, enable **Include superseded / historical documents**. The date filter still applies. The evaluator enables historical results, so its output can differ from a default Ask query.

The planner recognizes distinctive phrases from titles and identifiers. It adds searches constrained to individual documents and selects excerpts before displaying the results. If a year and a document category point to several possible versions, name the particular document. Matching both sources does not guarantee a complete answer.

On the Relationships page, **Auto-Detect Cross-Doc Links** scans structured passages for explicit identifiers. It also imports entries from \`backend/app/detection/reviewed_links.json\` when both file hashes match. Existing directed pairs are preserved. A subsequent scan can restore a deleted catalogue link.

The supplied mapping is an inference for commercial banks based on the [withdrawal notice](https://www.rbi.org.in/Scripts/BS_CircularIndexDisplay.aspx?Id=13170), [Department of Regulation annex, entry 166](https://www.rbi.org.in/Scripts/NotificationUserWithdrawnCircular.aspx) and [commercial-bank directions, paragraphs 351 and 464–465](https://rbi.org.in/Scripts/BS_ViewMasDirections.aspx?id=13140). The withdrawal date and the dates in the loan provisions serve different purposes. The earlier circular covers additional institution types. Review the applicable scope and savings provisions separately. Dates apply to document selection. Archived text from individual historical amendments cannot be reconstructed from a single updated PDF.

### Local retrieval and evaluation

Loopback MongoDB and mongomock workers reuse token counts and vectors for up to five minutes for libraries of up to 16,000 structured chunks. Memory use scales with corpus size per worker. Uploads change the index revision. Restart the API after manual database edits for immediate refresh. Search checks document eligibility at request time. The index stores no answers. Larger libraries and unsupported filters use the database search path.

Run python scripts/holdout_check.py results.json --seed 12345 with the local API running and the reference library installed. Use the same seed for comparisons. The benchmark checks cited facts and relationships. Synthetic documents run separately in memory.
