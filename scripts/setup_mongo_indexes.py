"""
MongoDB Atlas Index Setup Script.
Creates all required indexes including:
  - Regular indexes (for filtering)
  - Atlas Search indexes (for keyword retrieval)
  - Atlas Vector Search indexes (for semantic retrieval)

Run this script once after database creation.
NOTE: Vector Search and Atlas Search indexes must be created via Atlas UI or Atlas CLI.
This script creates the regular indexes automatically and prints instructions for the Atlas indexes.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))

from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))

from app.database import setup_indexes, ping_db, get_sync_db


from app.config import get_settings


def vector_definition():
    db = get_sync_db()
    sample = db.chunks.find_one({"embedding": {"$ne": None}}, {"embedding": 1})
    dimensions = len(sample["embedding"]) if sample else get_settings().embedding_dimensions
    if sample and db.chunks.find_one({"embedding": {"$type": "array", "$not": {"$size": dimensions}}}, {"_id": 1}):
        raise ValueError("Mixed vector dimensions. Re-embed the collection with one model first.")
    fields = [{"type": "vector", "path": "embedding", "numDimensions": dimensions, "similarity": "cosine"}]
    fields.extend({"type": "filter", "path": name} for name in (
        "document_status", "document_id", "effective_date", "metadata.chunking_strategy",
        "metadata.issuer", "metadata.source_type", "metadata.binding_status", "metadata.document_type",
    ))
    return {"fields": fields}


ATLAS_SEARCH_CHUNKS_DEFINITION = {
    "name": "chunks_text_index",
    "definition": {
        "mappings": {
            "dynamic": False,
            "fields": {
                "text": {"type": "string", "analyzer": "lucene.english"},
                "section_title": {"type": "string"},
                "section_number": {"type": "string"},
                "document_status": {"type": "string"},
                "document_id": {"type": "string"},
            },
        }
    },
}

ATLAS_SEARCH_DOCS_DEFINITION = {
    "name": "documents_text_index",
    "definition": {
        "mappings": {
            "dynamic": False,
            "fields": {
                "title": {"type": "string", "analyzer": "lucene.english"},
                "summary": {"type": "string", "analyzer": "lucene.english"},
                "issuer": {"type": "string"},
                "status": {"type": "string"},
            },
        }
    },
}


def main():
    print("ReguLens — MongoDB Atlas Index Setup")
    print("=" * 50)

    # Test connection
    if not ping_db():
        print("ERROR: Cannot connect to MongoDB Atlas. Check MONGODB_URI in .env")
        sys.exit(1)

    print("[OK] Connected to MongoDB")

    # Create regular indexes
    setup_indexes()
    print("[OK] Regular MongoDB indexes created")

    # Print Atlas UI instructions
    print("\n" + "=" * 50)
    print("MANUAL STEPS REQUIRED IN MONGODB ATLAS UI:")
    print("=" * 50)

    print("\n1. CREATE ATLAS VECTOR SEARCH INDEX")
    print("   Collection: chunks")
    print("   Index Name: chunks_vector_index")
    print("   JSON Definition:")
    import json
    print(json.dumps(vector_definition(), indent=2))

    print("\n2. CREATE ATLAS SEARCH INDEX (for chunks)")
    print("   Collection: chunks")
    print("   Index Name: chunks_text_index")
    print("   JSON Definition:")
    print(json.dumps(ATLAS_SEARCH_CHUNKS_DEFINITION["definition"], indent=2))

    print("\n3. CREATE ATLAS SEARCH INDEX (for documents)")
    print("   Collection: documents")
    print("   Index Name: documents_text_index")
    print("   JSON Definition:")
    print(json.dumps(ATLAS_SEARCH_DOCS_DEFINITION["definition"], indent=2))

    print("\n" + "=" * 50)
    print("Go to: https://cloud.mongodb.com → Your Cluster → Search → Create Index")
    print("=" * 50)


if __name__ == "__main__":
    main()
