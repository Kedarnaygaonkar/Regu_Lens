"""
Seed the golden real-RBI evaluation dataset into MongoDB.

NOTE: The previous synthetic evaluation dataset (fake `doc_2019_circular`,
`doc_2022_amendment`, `doc_2024_master_direction` IDs) has been archived to
`data/synthetic_archive/seed_evaluation_synthetic.py`.
This script loads `data/rbi_eval/golden_rbi_eval.json`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "backend"))

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")

GOLDEN_PATH = REPO_ROOT / "data" / "rbi_eval" / "golden_rbi_eval.json"


def load_evaluation_cases():
    if not GOLDEN_PATH.exists():
        raise FileNotFoundError(f"Golden RBI eval file missing: {GOLDEN_PATH}")
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8")).get("cases", [])


def seed_to_mongodb():
    from app.database import Collections, get_sync_db

    cases = load_evaluation_cases()
    db = get_sync_db()
    col = db[Collections.EVALUATION_CASES]

    inserted = 0
    updated = 0
    for case in cases:
        result = col.update_one({"case_id": case["case_id"]}, {"$set": case}, upsert=True)
        if result.upserted_id:
            inserted += 1
        else:
            updated += 1

    print(f"Golden RBI evaluation cases seeded: {inserted} inserted, {updated} updated (total={len(cases)})")


if __name__ == "__main__":
    seed_to_mongodb()
