"""
ReguLens FastAPI Application Entry Point.
"""
from __future__ import annotations

import logging
import os

from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import JSONResponse
from starlette.datastructures import Headers
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    ask_router,
    detection_router,
    documents_router,
    evaluation_router,
    health_router,
    relationships_router,
    search_router,
)
from app.api.workspace import router as workspace_router
from app.config import get_settings
from app.database import is_mock_db, ping_db, setup_indexes
from app.utils.logging import setup_logging

setup_logging("DEBUG" if os.getenv("DEBUG", "false").lower() == "true" else "INFO")
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    startup_event()
    try:
        yield
    finally:
        shutdown_event()


app = FastAPI(
    lifespan=lifespan,
    title="ReguLens API",
    description=(
        "Version-Aware Regulatory Intelligence & Retrieval System for Reserve Bank of India (RBI) "
        "Master Directions, circulars, financial literacy brochures, and posters. "
        "Provides OCR-enabled ingestion, hybrid retrieval, supersession tracking, "
        "guidance-vs-binding drift detection, citation-locked RAG, and audit export."
    ),
    version="1.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
_MAX_BODY = 32 * 1024 * 1024


class LocalRequests:
    """Reject foreign browser writes and enforce limits before multipart parsing."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] in {"OPTIONS", "GET", "HEAD"}:
            return await self.app(scope, receive, send)
        headers = Headers(scope=scope)
        origin = headers.get("origin")
        same = f'{scope["scheme"]}://{headers.get("host")}'
        if origin is not None and origin not in _ORIGINS and origin != same:
            return await JSONResponse({"detail": "Origin denied"}, 403)(scope, receive, send)
        limit = _MAX_BODY if scope["path"].rstrip("/") == "/documents/upload" else 1024 * 1024
        size = headers.get("content-length", "0")
        if not size.isdecimal() or len(size) > 10 or int(size) > limit:
            return await JSONResponse({"detail": "Request too large"}, 413)(scope, receive, send)
        total = 0

        async def bounded():
            nonlocal total
            message = await receive()
            total += len(message.get("body", b""))
            if total > limit:
                raise HTTPException(413, "Request too large")
            return message
        return await self.app(scope, bounded, send)


app.add_middleware(LocalRequests)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "backend", "testserver"])
app.add_middleware(
    CORSMiddleware,
    allow_origins=_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(documents_router)
app.include_router(search_router)
app.include_router(ask_router)
app.include_router(relationships_router)
app.include_router(detection_router)
app.include_router(evaluation_router)
app.include_router(workspace_router)


def _warm_local_search():
    """Build the local corpus index concurrently with database index checks."""
    try:
        from app.retrieval.local_index import current_index
        current_index()
    except Exception:
        logger.warning("Search warmup failed. The first search will retry.", exc_info=True)


def startup_event():
    logger.info("ReguLens API starting up…")
    settings = get_settings()
    logger.info(f"Storage backend: {settings.storage_backend} | DB: {settings.mongodb_database}")
    logger.info(f"Embedding provider: {settings.embedding_provider} | LLM provider: {settings.llm_provider}")

    if ping_db():
        kind = "mongomock (in-memory)" if is_mock_db() else "MongoDB"
        logger.info(f"✓ {kind} connected")
        if not is_mock_db() and settings.embedding_provider == "local":
            from threading import Thread
            Thread(target=_warm_local_search, name="search-warmup", daemon=True).start()
        setup_indexes()
        logger.info("✓ Database indexes ensured")
    else:
        logger.error("✗ MongoDB connection failed — check MONGODB_URI or set STORAGE_BACKEND=mongomock")

    os.makedirs(settings.upload_dir, exist_ok=True)
    logger.info("ReguLens API ready")


def shutdown_event():
    logger.info("ReguLens API shutting down")


@app.get("/", include_in_schema=False)
def root():
    return {"message": "ReguLens API — see /docs for API reference"}
