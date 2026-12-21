"""Detection package."""
from app.detection.duplicate_detector import (
    detect_exact_duplicates,
    detect_near_duplicates,
    detect_semantic_duplicates,
    run_full_duplicate_detection,
)
from app.detection.supersession_engine import (
    auto_detect_and_link_relationships,
    create_relationship,
    delete_relationship,
    detect_relationships_from_text,
    get_all_relationships,
    get_document_lineage,
    resolve_current_status,
    resolve_operative_rule,
)
from app.detection.drift_detector import (
    build_audit_payload,
    render_audit_markdown,
    run_drift_check,
)

__all__ = [
    "detect_exact_duplicates",
    "detect_near_duplicates",
    "detect_semantic_duplicates",
    "run_full_duplicate_detection",
    "auto_detect_and_link_relationships",
    "create_relationship",
    "delete_relationship",
    "detect_relationships_from_text",
    "get_all_relationships",
    "get_document_lineage",
    "resolve_current_status",
    "resolve_operative_rule",
    "run_drift_check",
    "build_audit_payload",
    "render_audit_markdown",
]
