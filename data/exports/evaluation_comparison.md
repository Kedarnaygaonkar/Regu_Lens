# ReguLens Evaluation: Baseline (500/100) vs. Structure-Aware + Version-Aware

- **Generated at**: 2026-12-21T08:11:46.343669+00:00
- **Real Corpus**: 8 documents, 692 sections, 1151 structure-aware chunks, 512 baseline naive chunks (500 tok / 100 overlap)
- **Ingestion Time**: 186.74s
- **Duplicate Groups**: 36 exact, 24 near-duplicate (SimHash + RapidFuzz)
- **Auto-Detected Relationship Links**: 0

## Overall Metrics (k=10, 15 real-corpus cases)

| System | Recall@10 | Precision@10 | MRR | Groundedness | Answer Corr. | Citation Acc. | Supersession Acc. | Cross-Doc Acc. | Avg Latency (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| naive_rag | 90.00% | 48.33% | 93.33% | 0.00% | 26.67% | 0.00% | 0.00% | 100.00% | 94.3 |
| regulens | 90.00% | 53.89% | 95.00% | 59.09% | 70.00% | 70.00% | 90.00% | 100.00% | 324.8 |

## Per-Category Breakdown (ReguLens)

| Category | Cases | Recall@10 | Precision@10 | Groundedness | Citation Acc. |
|---|---:|---:|---:|---:|---:|
| CITATION | 2 | 100.00% | 50.00% | 67.49% | 100.00% |
| CROSS_DOCUMENT | 3 | 66.67% | 61.11% | 69.95% | 50.00% |
| GUIDANCE_VS_BINDING | 1 | 50.00% | 25.00% | 50.00% | 0.00% |
| INSUFFICIENT_EVIDENCE | 1 | 100.00% | 50.00% | 0.00% | 0.00% |
| SINGLE_DOCUMENT | 5 | 100.00% | 63.33% | 67.38% | 90.00% |
| SUPERSESSION | 1 | 100.00% | 50.00% | 33.33% | 50.00% |
| TABLE_QUESTION | 2 | 100.00% | 41.66% | 60.66% | 100.00% |
