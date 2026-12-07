"""FastAPI integration tests for inspection, X-Ray, RAM sessions, wipe, and batch ZIP."""

from __future__ import annotations

import io
import json
import zipfile

from fastapi.testclient import TestClient

from pdf_zowis.api.app import app, session_store
from tests.fixtures import build_huntington_profile_pdf, build_signed_pdf

client = TestClient(app)


def test_api_inspect_endpoint_schema():
    pdf_bytes = build_huntington_profile_pdf(pages=2)
    resp = client.post(
        "/api/v1/inspect",
        files={"file": ("Huntington_Briefing.pdf", pdf_bytes, "application/pdf")},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["document_name"] == "Huntington_Briefing.pdf"
    assert data["page_count"] == 2
    assert data["findings_summary"]["zero_opacity_watermarks_count"] == 18
    assert (
        data["findings_summary"]["classification"]
        == "RECIPIENT_TILED_TRACKING_WATERMARK"
    )


def test_api_session_xray_sanitize_and_wipe():
    session_store.clear_all()
    pdf_bytes = build_huntington_profile_pdf(pages=2)

    r_create = client.post(
        "/api/v1/sessions",
        files={"file": ("doc.pdf", pdf_bytes, "application/pdf")},
    )
    assert r_create.status_code == 200
    sid = r_create.json()["session_id"]
    assert session_store.active_count() == 1

    r_xray = client.get(f"/api/v1/sessions/{sid}/xray")
    assert r_xray.status_code == 200
    assert r_xray.headers["content-type"] == "application/pdf"

    r_san = client.post(
        f"/api/v1/sessions/{sid}/sanitize",
        json={"policy_acknowledged": True},
    )
    assert r_san.status_code == 200
    assert r_san.json()["report"]["removed_text_blocks"] == 18
    assert r_san.json()["report"]["verification"]["max_mse"] == 0.0

    # Download with wipe_after_download=true removes session immediately
    r_dl = client.get(f"/api/v1/sessions/{sid}/sanitized?wipe_after_download=true")
    assert r_dl.status_code == 200
    assert r_dl.headers["content-type"] == "application/pdf"
    assert session_store.active_count() == 0


def test_api_signed_pdf_blocked_then_confirmed():
    signed_bytes = build_signed_pdf()
    r_create = client.post(
        "/api/v1/sessions",
        files={"file": ("signed.pdf", signed_bytes, "application/pdf")},
    )
    sid = r_create.json()["session_id"]

    r_blocked = client.post(
        f"/api/v1/sessions/{sid}/sanitize",
        json={"policy_acknowledged": True, "confirm_invalidate_signature": False},
    )
    assert r_blocked.status_code == 409
    assert r_blocked.json()["detail"]["code"] == "SIGNED_PDF_BLOCKED"

    r_ok = client.post(
        f"/api/v1/sessions/{sid}/sanitize",
        json={"policy_acknowledged": True, "confirm_invalidate_signature": True},
    )
    assert r_ok.status_code == 200
    client.delete(f"/api/v1/sessions/{sid}")


def test_api_batch_sanitize_zip():
    pdf1 = build_huntington_profile_pdf(pages=1, payload="Batch One - Ref 1")
    pdf2 = build_huntington_profile_pdf(pages=1, payload="Batch Two - Ref 2")

    resp = client.post(
        "/api/v1/batch/sanitize",
        files=[
            ("files", ("one.pdf", pdf1, "application/pdf")),
            ("files", ("two.pdf", pdf2, "application/pdf")),
        ],
        data={"options_json": json.dumps({"policy_acknowledged": True})},
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/zip"

    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        names = set(zf.namelist())
        assert "one_sanitized.pdf" in names
        assert "two_sanitized.pdf" in names
        assert "batch_report.json" in names
        summary = json.loads(zf.read("batch_report.json"))
        assert len(summary) == 2
        assert all(item["ok"] is True for item in summary)
