"""Portable offline validation shared by benchmark and ingestion scripts."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parents[1] / "data" / "rbi_sebi_raw"


def checked_documents(folder=ROOT):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    docs = []
    for entry in manifest["documents"]:
        if entry["status"] != "downloaded":
            continue
        path = (folder / entry["filename"]).resolve()
        if path.parent != folder.resolve() or not path.is_file():
            raise FileNotFoundError(f"Missing {entry['filename']}. Run scripts/fetch_rbi_sebi_corpus.py first.")
        contents = path.read_bytes()
        if not contents.startswith(b"%PDF") or hashlib.sha256(contents).hexdigest() != entry.get("sha256"):
            raise ValueError(f"Bad PDF or SHA-256 mismatch: {path.name}")
        docs.append({**entry, "local_path": str(path)})
    if not docs or len(docs) != manifest.get("downloaded_count"):
        raise ValueError("Corpus is empty or incomplete")
    return docs
