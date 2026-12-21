# ReguLens 1x / 5x / 10x Scalability Benchmark

- **Generated at**: 2026-12-21T08:29:28.575489+00:00
- **Backend**: mongomock (isolated ReguLens_Bench)
- **Embeddings**: `mock-embedding-v1` (384-dim float32)
- **Isolation Note**: 1x uses the 8 authentic RBI PDFs from data/rbi_sebi_raw/; 5x and 10x repeat load strictly inside the isolated benchmark DB (never mixed into /ask or evaluation).

| Scale | Docs | Sections | Chunks | Ingest (s) | Embed (chunks/s) | Text (MB) | Vector Est. (MB) | SimHash Dedup (s) | Retrieval p50 (ms) | Retrieval p95 (ms) | Peak Mem (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1x | 8 | 357 | 1210 | 2.86 | 962.0 | 0.82 | 1.77 | 0.3 | 317.5 | 322.6 | 337.46 |
| 5x | 40 | 1785 | 6050 | 36.64 | 989.4 | 4.08 | 8.86 | 1.71 | 1812.0 | 1866.6 | 430.66 |
| 10x | 80 | 3570 | 12100 | 137.41 | 991.6 | 8.15 | 17.72 | 4.77 | 6033.8 | 6102.2 | 475.04 |
