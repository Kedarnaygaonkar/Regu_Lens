"""
MongoDB connection management for ReguLens.
Supports MongoDB Atlas, local MongoDB Community Server, and in-memory mongomock
(for zero-infra local runs & tests via STORAGE_BACKEND=mongomock or mongodb_uri=mongomock://local).
"""
from __future__ import annotations

import logging
from typing import Optional

import pymongo
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database

from app.config import get_settings

logger = logging.getLogger(__name__)

# ─── Sync client (for scripts and FastAPI sync routes) ────────────────────────
_sync_client: Optional[MongoClient] = None
_using_mock: bool = False


def is_mock_db() -> bool:
    return _using_mock


def reset_clients() -> None:
    """Reset cached clients (useful in tests when env vars change)."""
    global _sync_client, _async_client, _using_mock
    _sync_client = None
    _async_client = None
    _using_mock = False


def get_sync_client() -> MongoClient:
    global _sync_client, _using_mock
    if _sync_client is None:
        settings = get_settings()
        use_mock = (
            settings.storage_backend == "mongomock"
            or settings.mongodb_uri.startswith("mongomock://")
        )
        if use_mock:
            import mongomock
            _sync_client = mongomock.MongoClient()
            _using_mock = True
            logger.info("In-memory mongomock client created")
        else:
            _sync_client = MongoClient(
                settings.mongodb_uri,
                serverSelectionTimeoutMS=3000,
            )
            _using_mock = False
            logger.info("Sync MongoDB client created")
    return _sync_client


def get_sync_db() -> Database:
    settings = get_settings()
    return get_sync_client()[settings.mongodb_database]


def get_sync_collection(name: str) -> Collection:
    return get_sync_db()[name]


# ─── Async client (for FastAPI async routes) ─────────────────────────────────
_async_client = None


def get_async_client():
    global _async_client
    if _async_client is None:
        import motor.motor_asyncio
        settings = get_settings()
        _async_client = motor.motor_asyncio.AsyncIOMotorClient(
            settings.mongodb_uri,
            serverSelectionTimeoutMS=3000,
        )
        logger.info("Async MongoDB client created")
    return _async_client


def get_async_db():
    settings = get_settings()
    return get_async_client()[settings.mongodb_database]


def get_async_collection(name: str):
    return get_async_db()[name]


# ─── Collection name constants ────────────────────────────────────────────────
class Collections:
    DOCUMENTS = "documents"
    SECTIONS = "sections"
    CHUNKS = "chunks"
    DOCUMENT_RELATIONSHIPS = "document_relationships"
    DUPLICATE_GROUPS = "duplicate_groups"
    EVALUATION_CASES = "evaluation_cases"
    EVALUATION_RESULTS = "evaluation_results"
    QUERY_LOGS = "query_logs"
    DRIFT_REPORTS = "drift_reports"


# ─── Index setup (run once at startup or via script) ─────────────────────────
def setup_indexes(db: Optional[Database] = None) -> None:
    """Create all required MongoDB indexes. Safe to run multiple times (idempotent)."""
    if db is None:
        db = get_sync_db()

    logger.info("Setting up MongoDB indexes…")

    # documents
    docs = db[Collections.DOCUMENTS]
    docs.create_indexes([
        pymongo.IndexModel("document_id", unique=True),
        pymongo.IndexModel("content_hash"),
        pymongo.IndexModel("status"),
        pymongo.IndexModel("issuer"),
        pymongo.IndexModel("document_type"),
        pymongo.IndexModel("source_type"),
        pymongo.IndexModel("binding_status"),
        pymongo.IndexModel([("publication_date", pymongo.DESCENDING)]),
        pymongo.IndexModel([("effective_date", pymongo.DESCENDING)]),
    ])

    # sections
    secs = db[Collections.SECTIONS]
    secs.create_indexes([
        pymongo.IndexModel("section_id", unique=True),
        pymongo.IndexModel("document_id"),
        pymongo.IndexModel("content_hash"),
    ])

    # chunks
    chunks = db[Collections.CHUNKS]
    chunks.create_indexes([
        pymongo.IndexModel("chunk_id", unique=True),
        pymongo.IndexModel("document_id"),
        pymongo.IndexModel("section_id"),
        pymongo.IndexModel("content_hash"),
        pymongo.IndexModel("document_status"),
        pymongo.IndexModel("source_type"),
        pymongo.IndexModel("binding_status"),
        pymongo.IndexModel([("created_at", pymongo.DESCENDING)]),
    ])

    # document_relationships
    rels = db[Collections.DOCUMENT_RELATIONSHIPS]
    rels.create_indexes([
        pymongo.IndexModel("relationship_id", unique=True),
        pymongo.IndexModel("source_document_id"),
        pymongo.IndexModel("target_document_id"),
        pymongo.IndexModel("relationship_type"),
    ])

    # duplicate_groups
    dups = db[Collections.DUPLICATE_GROUPS]
    dups.create_indexes([
        pymongo.IndexModel("group_id", unique=True),
        pymongo.IndexModel("canonical_chunk_id"),
    ])

    # evaluation_cases
    evals = db[Collections.EVALUATION_CASES]
    evals.create_indexes([
        pymongo.IndexModel("case_id", unique=True),
        pymongo.IndexModel("question_type"),
    ])

    # evaluation_results
    results = db[Collections.EVALUATION_RESULTS]
    results.create_index([("case_id", 1), ("system_name", 1)])

    # query_logs
    logs = db[Collections.QUERY_LOGS]
    logs.create_index([("created_at", pymongo.DESCENDING)])

    logger.info("MongoDB indexes created successfully")


def ping_db() -> bool:
    """Returns True if the database is reachable."""
    try:
        client = get_sync_client()
        if _using_mock:
            return True
        client.admin.command("ping")
        return True
    except Exception as exc:
        logger.error(f"MongoDB ping failed: {exc}")
        return False
