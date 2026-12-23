# ReguLens 1x / 5x / 10x Scalability Benchmark

- **Generated at**: 2026-12-21T18:22:53.852508+00:00
- **Backend**: mongomock (isolated ReguLens_Bench)
- **Embeddings**: `mock-embedding-v1` (384-dim float32)
- **Isolation Note**: 1x uses verified PDFs parsed once without OCR. Timings exclude parsing. 5x and 10x repeat load strictly inside the isolated benchmark DB (never mixed into /ask or evaluation).

| Scale | Docs | Sections | Chunks | Post-parse load (s) | Embed (chunks/s) | Text (MB) | Vector Est. (MB) | SimHash buckets (s) | Retrieval p50 (ms) | Retrieval p95 (ms) | Max sampled RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1x | 8 | 700 | 1227 | 5.96 | 389.3 | 0.82 | 1.8 | 0.63 | 716.1 | 777.7 | 336.65 |
| 5x | 40 | 3500 | 6135 | 94.26 | 354.2 | 4.12 | 8.99 | 4.12 | 4693.7 | 5009.5 | 430.31 |
| 10x | 80 | 7000 | 12270 | 275.05 | 330.0 | 8.25 | 17.97 | 4.93 | 6236.8 | 6565.7 | 544.61 |
