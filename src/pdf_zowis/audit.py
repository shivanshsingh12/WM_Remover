"""Local metadata-only JSONL audit logging for governance & compliance (Section 2.4)."""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_AUDIT_LOG_PATH = Path(os.environ.get("PDF_ZOWIS_AUDIT_LOG", "pdf_zowis_audit.jsonl"))


def sha256_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def record_audit_event(
    *,
    action: str,
    document_name: str,
    doc_sha256: str,
    policy_acknowledged: bool,
    details: dict[str, Any] | None = None,
    log_path: Path | None = None,
) -> None:
    """Append a metadata-only audit entry (never stores PDF bytes or raw payloads if avoidable)."""
    target = log_path or DEFAULT_AUDIT_LOG_PATH
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "action": action,
        "document_name": document_name,
        "document_sha256": doc_sha256,
        "policy_acknowledged": policy_acknowledged,
        "details": details or {},
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
