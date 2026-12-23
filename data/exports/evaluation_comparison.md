# ReguLens Evaluation: Baseline (500/100) vs. Structure-Aware + Version-Aware

- **Generated at**: 2026-12-22T09:21:35.179867+00:00
- **Real Corpus**: 8 documents, 700 sections, 1228 structure-aware chunks, 512 baseline naive chunks (500 tok / 100 overlap)
- **Ingestion Time**: 183.47s
- **Duplicate Groups**: 33 exact, 22 near-duplicate (SimHash + RapidFuzz)
- **New relationship links**: 1 (1 from the reviewed catalogue)

The detector uses reviewed hash pairs and identifier matches. Both systems use verified extracts. Reference F1 is lexical similarity, not human accuracy. Retrieval and citation means exclude abstention cases. Link and multi-source metrics use applicable cases only. A zero for a category with no applicable cases is a placeholder.

## Overall Metrics (k=10, 15 cases)

| System | Recall@10 | Precision@10 | MRR | Quote fidelity | Reference F1 / abstention | Verified source coverage | Version link coverage | Multi-source coverage | Avg Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| naive_rag | 89.29% | 55.95% | 100.00% | 71.43% | 13.87% | 57.14% | 0.00% | 0.00% | 120.4 |
| regulens | 96.43% | 67.26% | 94.64% | 92.86% | 27.93% | 89.29% | 100.00% | 80.00% | 565.0 |

## Per-Category Breakdown (ReguLens)

| Category | Cases | Recall@10 | Precision@10 | Quote fidelity | Verified source coverage |
|---|---:|---:|---:|---:|---:|
| CITATION | 2 | 100.00% | 50.00% | 100.00% | 75.00% |
| CROSS_DOCUMENT | 3 | 100.00% | 100.00% | 100.00% | 100.00% |
| GUIDANCE_VS_BINDING | 1 | 50.00% | 25.00% | 0.00% | 0.00% |
| INSUFFICIENT_EVIDENCE | 1 | 0.00% | 0.00% | 0.00% | 0.00% |
| SINGLE_DOCUMENT | 5 | 100.00% | 66.67% | 100.00% | 100.00% |
| SUPERSESSION | 1 | 100.00% | 100.00% | 100.00% | 100.00% |
| TABLE_QUESTION | 2 | 100.00% | 41.66% | 100.00% | 100.00% |\n