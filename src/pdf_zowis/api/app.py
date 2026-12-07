"""FastAPI REST API for PDF-ZOWIS (local/on-premise, zero outbound telemetry)."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from pdf_zowis.api.session_store import RamSessionStore
from pdf_zowis.cli import report_to_csv, report_to_markdown
from pdf_zowis.models import InspectionReport, SanitizeOptions, SanitizeReport
from pdf_zowis.pipeline import clean_residual_pdf, inspect_pdf, sanitize_pdf, xray_pdf
from pdf_zowis.preflight import (
    InvalidPdfError,
    PasswordRequiredError,
    PdfZowisError,
    PolicyNotAcknowledgedError,
    SignedPdfBlockedError,
    VisualVerificationFailedError,
)

app = FastAPI(
    title="PDF-ZOWIS API",
    version="0.1.0",
    description="PDF Zero-Opacity Watermark Inspector & Sanitizer",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

session_store = RamSessionStore(ttl_seconds=900.0)


class SessionCreateResponse(BaseModel):
    session_id: str
    inspection: InspectionReport


class SessionSanitizeResponse(BaseModel):
    session_id: str
    sanitized_ready: bool
    report: SanitizeReport


def _map_zowis_error(exc: PdfZowisError) -> HTTPException:
    if isinstance(exc, PasswordRequiredError):
        return HTTPException(
            status_code=401,
            detail={"code": "PASSWORD_REQUIRED", "message": str(exc)},
        )
    if isinstance(exc, SignedPdfBlockedError):
        return HTTPException(
            status_code=409,
            detail={"code": "SIGNED_PDF_BLOCKED", "message": str(exc)},
        )
    if isinstance(exc, PolicyNotAcknowledgedError):
        return HTTPException(
            status_code=400,
            detail={"code": "POLICY_NOT_ACKNOWLEDGED", "message": str(exc)},
        )
    if isinstance(exc, VisualVerificationFailedError):
        return HTTPException(
            status_code=422,
            detail={"code": "VISUAL_VERIFICATION_FAILED", "message": str(exc)},
        )
    if isinstance(exc, InvalidPdfError):
        return HTTPException(
            status_code=400,
            detail={"code": "INVALID_PDF", "message": str(exc)},
        )
    return HTTPException(status_code=400, detail={"code": "PDF_ZOWIS_ERROR", "message": str(exc)})


@app.get("/api/v1/health")
def health() -> dict[str, object]:
    return {"status": "ok", "active_sessions": session_store.active_count()}


@app.post("/api/v1/inspect", response_model=InspectionReport)
async def api_inspect(
    file: UploadFile = File(...),
    alpha_threshold: float = Query(0.65, ge=0.0, le=1.0),
    max_image_alpha: float = Query(0.85, ge=0.0, le=1.0),
    password: str | None = Form(default=None),
) -> InspectionReport:
    """Section 8.1 forensic inspection endpoint."""
    raw = await file.read()
    try:
        return inspect_pdf(
            raw,
            document_name=file.filename or "document.pdf",
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
            password=password,
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc


@app.post("/api/v1/sanitize")
async def api_stateless_sanitize(
    file: UploadFile = File(...),
    options_json: str = Form(default="{}"),
) -> Response:
    """Stateless single-call sanitization returning sanitized PDF bytes directly."""
    raw = await file.read()
    try:
        opts = SanitizeOptions.model_validate_json(options_json)
        clean_bytes, report = sanitize_pdf(
            raw,
            options=opts,
            document_name=file.filename or "document.pdf",
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    fname = (file.filename or "document.pdf").removesuffix(".pdf") + "_sanitized.pdf"
    return Response(
        content=clean_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "X-Zowis-Removed-Blocks": str(report.removed_text_blocks),
            "X-Zowis-Max-MSE": str(report.verification.max_mse),
        },
    )


@app.post("/api/v1/sessions", response_model=SessionCreateResponse)
async def create_session(
    file: UploadFile = File(...),
    alpha_threshold: float = Query(0.65, ge=0.0, le=1.0),
    max_image_alpha: float = Query(0.85, ge=0.0, le=1.0),
    password: str | None = Form(default=None),
) -> SessionCreateResponse:
    """Upload PDF into ephemeral RAM-only session and return inspection report."""
    raw = await file.read()
    doc_name = file.filename or "document.pdf"
    try:
        report = inspect_pdf(
            raw,
            document_name=doc_name,
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
            password=password,
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc

    sess = session_store.create(doc_name, raw, password=password)
    return SessionCreateResponse(session_id=sess.session_id, inspection=report)


@app.get("/api/v1/sessions/{session_id}/original")
def get_original_pdf(session_id: str) -> Response:
    sess = session_store.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found or expired.")
    return Response(
        content=bytes(sess.original_pdf),
        media_type="application/pdf",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/v1/sessions/{session_id}/xray")
def get_xray_pdf(
    session_id: str,
    alpha_threshold: float = Query(0.65, ge=0.0, le=1.0),
    max_image_alpha: float = Query(0.85, ge=0.0, le=1.0),
    include_ocr_protected: bool = Query(False),
) -> Response:
    sess = session_store.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found or expired.")
    try:
        xray_bytes, _report = xray_pdf(
            bytes(sess.original_pdf),
            document_name=sess.document_name,
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
            include_ocr_protected=include_ocr_protected,
            password=sess.password,
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc

    fname = sess.document_name.removesuffix(".pdf") + "_xray.pdf"
    return Response(
        content=xray_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{fname}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/v1/sessions/{session_id}/report")
def export_report(
    session_id: str,
    format: str = Query("json", pattern="^(json|markdown|csv)$"),
    alpha_threshold: float = Query(0.65, ge=0.0, le=1.0),
    max_image_alpha: float = Query(0.85, ge=0.0, le=1.0),
) -> Response:
    sess = session_store.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found or expired.")
    report = inspect_pdf(
        bytes(sess.original_pdf),
        document_name=sess.document_name,
        alpha_threshold=alpha_threshold,
        max_image_alpha=max_image_alpha,
        password=sess.password,
    )
    if format == "json":
        return PlainTextResponse(report.model_dump_json(indent=2), media_type="application/json")
    if format == "markdown":
        return PlainTextResponse(report_to_markdown(report), media_type="text/markdown")
    return PlainTextResponse(report_to_csv(report), media_type="text/csv")


@app.post("/api/v1/sessions/{session_id}/sanitize", response_model=SessionSanitizeResponse)
def sanitize_session(session_id: str, options: SanitizeOptions) -> SessionSanitizeResponse:
    sess = session_store.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found or expired.")
    opts = options.model_copy(update={"password": options.password or sess.password})
    try:
        clean_bytes, report = sanitize_pdf(
            bytes(sess.original_pdf),
            options=opts,
            document_name=sess.document_name,
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc
    except Exception as exc:
        import traceback

        traceback.print_exc()
        raise HTTPException(
            status_code=500,
            detail={"code": "SANITIZE_INTERNAL_ERROR", "message": f"{type(exc).__name__}: {exc}"},
        ) from exc

    session_store.set_sanitized(session_id, clean_bytes)
    return SessionSanitizeResponse(
        session_id=session_id,
        sanitized_ready=True,
        report=report,
    )


@app.post("/api/v1/sessions/{session_id}/clean-residual", response_model=SessionSanitizeResponse)
def clean_residual_session(session_id: str, options: SanitizeOptions) -> SessionSanitizeResponse:
    sess = session_store.get(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found or expired.")
    opts = options.model_copy(update={"password": options.password or sess.password})
    try:
        clean_bytes, report = clean_residual_pdf(
            bytes(sess.original_pdf),
            options=opts,
            document_name=sess.document_name,
        )
    except PdfZowisError as exc:
        raise _map_zowis_error(exc) from exc

    session_store.set_sanitized(session_id, clean_bytes)
    return SessionSanitizeResponse(
        session_id=session_id,
        sanitized_ready=True,
        report=report,
    )


@app.get("/api/v1/sessions/{session_id}/sanitized")
def download_sanitized_pdf(
    session_id: str,
    wipe_after_download: bool = Query(True),
) -> Response:
    sess = session_store.get(session_id)
    if sess is None or sess.sanitized_pdf is None:
        raise HTTPException(status_code=404, detail="Sanitized PDF not available in session.")
    data = bytes(sess.sanitized_pdf)
    fname = sess.document_name.removesuffix(".pdf") + "_sanitized.pdf"
    if wipe_after_download:
        session_store.delete(session_id)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "Cache-Control": "no-store",
        },
    )


@app.delete("/api/v1/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, bool]:
    deleted = session_store.delete(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Session not found.")
    return {"wiped": True}


@app.post("/api/v1/batch/inspect")
async def batch_inspect(
    files: Annotated[list[UploadFile], File(...)],
    alpha_threshold: float = Query(0.65, ge=0.0, le=1.0),
    max_image_alpha: float = Query(0.85, ge=0.0, le=1.0),
) -> list[dict[str, object]]:
    results: list[dict[str, object]] = []
    for f in files:
        raw = await f.read()
        name = f.filename or "document.pdf"
        try:
            rep = inspect_pdf(
                raw,
                document_name=name,
                alpha_threshold=alpha_threshold,
                max_image_alpha=max_image_alpha,
            )
            results.append({"ok": True, "report": rep.model_dump()})
        except PdfZowisError as exc:
            results.append({"ok": False, "document_name": name, "error": str(exc)})
    return results


@app.post("/api/v1/batch/sanitize")
async def batch_sanitize(
    files: Annotated[list[UploadFile], File(...)],
    options_json: str = Form(default="{}"),
) -> StreamingResponse:
    try:
        opts = SanitizeOptions.model_validate_json(options_json)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid options_json: {exc}") from exc

    if not opts.policy_acknowledged:
        raise HTTPException(
            status_code=400,
            detail={
                "code": "POLICY_NOT_ACKNOWLEDGED",
                "message": "Authorized-use policy acknowledgment is required.",
            },
        )

    zip_buf = io.BytesIO()
    summary: list[dict[str, object]] = []

    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            raw = await f.read()
            name = f.filename or "document.pdf"
            try:
                clean_bytes, rep = sanitize_pdf(raw, options=opts, document_name=name)
                clean_name = name.removesuffix(".pdf") + "_sanitized.pdf"
                zf.writestr(clean_name, clean_bytes)
                summary.append({"ok": True, "document_name": name, "report": rep.model_dump()})
            except PdfZowisError as exc:
                summary.append({"ok": False, "document_name": name, "error": str(exc)})

        zf.writestr("batch_report.json", json.dumps(summary, indent=2))

    zip_buf.seek(0)
    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={
            "Content-Disposition": 'attachment; filename="pdf_zowis_sanitized_batch.zip"',
            "Cache-Control": "no-store",
        },
    )


# Mount built React UI if present
_FRONTEND_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if _FRONTEND_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_FRONTEND_DIST), html=True), name="ui")
