"""
ARCHIVED / REDIRECTED — Synthetic fixtures have been moved to `data/synthetic_archive/`.

To avoid polluting retrieval or evaluation with synthetic data, this script is no longer
used for production ingestion. Real RBI documents live in `data/rbi_raw/` and are managed
by `scripts/download_rbi_docs.py`, `scripts/manifest_rbi_corpus.py`, and
`scripts/ingest_official_rbi_docs.py`.
"""
from __future__ import annotations

import sys


def main():
    print(
        "Synthetic document generation has been archived to data/synthetic_archive/create_synthetic_docs.py.\n"
        "Use real RBI documents via:\n"
        "  python scripts/download_rbi_docs.py --all\n"
        "  python scripts/manifest_rbi_corpus.py\n"
        "  python scripts/ingest_official_rbi_docs.py --direct"
    )
    sys.exit(0)


if __name__ == "__main__":
    main()
