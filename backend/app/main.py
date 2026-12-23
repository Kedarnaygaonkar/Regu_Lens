"""
ReguLens FastAPI Application Entry Point.
"""
from __future__ import annotations

import logging
import os

from contextlib import asynccontextmanager
from fastapi import FastAPI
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

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_credentials=True,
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


def startup_event():
    logger.info("ReguLens API starting up…")
    settings = get_settings()
    logger.info(f"Storage backend: {settings.storage_backend} | DB: {settings.mongodb_database}")
    logger.info(f"Embedding provider: {settings.embedding_provider} | LLM provider: {settings.llm_provider}")

    if ping_db():
        kind = "mongomock (in-memory)" if is_mock_db() else "MongoDB"
        logger.info(f"✓ {kind} connected")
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
