"""v3.0 Residual Watermark Configuration Cleanup & Dead-State Elimination (DSE) Tests."""

from __future__ import annotations

import io

import pikepdf
from fastapi.testclient import TestClient
from pdfminer.high_level import extract_text

from pdf_zowis import SanitizeOptions, clean_residual_pdf, sanitize_pdf
from pdf_zowis.api.app import app, session_store
from tests.fixtures import _make_base_font, _pdf_to_bytes, build_visions_dual_layer_pdf


def _build_october_trailing_state_pdf() -> bytes:
    """Pattern 1: Visible content followed by dangling /gs2 gs /F4 20 Tf /DeviceRGB cs 0.82745... sc tail."""
    pdf = pikepdf.Pdf.new()
    f_body = pdf.make_indirect(_make_base_font())
    f_wm = pdf.make_indirect(_make_base_font())
    gs_wm = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.3, CA=0.3))

    stream = "\n".join(
        [
            "0 0 0 rg",
            "BT",
            "/F1 12 Tf",
            "1 0 0 1 72 700 Tm",
            "(October Bank Statement Balance: $5,432.10) Tj",
            "ET",
            "/gs2 gs",
            "/F4 20 Tf",
            "/DeviceRGB cs",
            "0.82745 0.82745 0.82745 sc",
        ]
    )
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=f_body, F4=f_wm),
            ExtGState=pikepdf.Dictionary(gs2=gs_wm),
        ),
        Contents=pdf.make_stream(stream.encode("latin-1")),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    return _pdf_to_bytes(pdf)


def _build_melissa_noop_qq_and_tail_pdf() -> bytes:
    """Pattern 2: 16 empty q /gs1 gs cm Q scopes + trailing /gs2 gs /F2 20 Tf ... sc tail."""
    pdf = pikepdf.Pdf.new()
    f_body = pdf.make_indirect(_make_base_font())
    f_wm = pdf.make_indirect(_make_base_font())
    gs1 = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.4, CA=0.4))
    gs2 = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.3, CA=0.3))

    lines = [
        "BT /F1 12 Tf 1 0 0 1 72 700 Tm (Melissa Statement Page 1) Tj ET",
    ]
    for idx in range(16):
        lines.extend(
            [
                "q",
                "/gs1 gs",
                f"282.84 282.84 -173.24 173.24 {80 + idx} 140 cm",
                "Q",
            ]
        )
    lines.extend(
        [
            "/gs2 gs",
            "/F2 20 Tf",
            "/DeviceRGB cs",
            "0.82745 0.82745 0.82745 sc",
        ]
    )

    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=f_body, F2=f_wm),
            ExtGState=pikepdf.Dictionary(gs1=gs1, gs2=gs2),
        ),
        Contents=pdf.make_stream("\n".join(lines).encode("latin-1")),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    return _pdf_to_bytes(pdf)


def test_v3_october_trailing_dead_state_cleanup():
    raw = _build_october_trailing_state_pdf()
    clean_bytes, rep = clean_residual_pdf(raw, options=SanitizeOptions(policy_acknowledged=True))

    rc = rep.residual_cleanup
    assert rc.pruned_dead_state_ops == 4
    assert "P1:/gs2" in rc.purged_extgstates
    assert "P1:/F4" in rc.purged_fonts
    assert rep.verification.executed is True
    assert rep.verification.mode == "strict"
    assert rep.verification.max_mse == 0.0
    assert rep.verification.min_ssim == 1.0

    with pikepdf.open(io.BytesIO(clean_bytes)) as p:
        res = p.pages[0].obj["/Resources"]
        assert "/ExtGState" not in res
        assert "/F4" not in res["/Font"]
        assert "/F1" in res["/Font"]
        stream_bytes = p.pages[0].Contents.read_bytes()
        assert b"/gs2" not in stream_bytes
        assert b"/F4" not in stream_bytes


def test_v3_melissa_noop_qq_and_tail_cleanup():
    raw = _build_melissa_noop_qq_and_tail_pdf()
    clean_bytes, rep = clean_residual_pdf(raw, options=SanitizeOptions(policy_acknowledged=True))

    rc = rep.residual_cleanup
    assert rc.collapsed_empty_qQ_scopes == 16
    assert rc.pruned_dead_state_ops == 4
    assert len(rc.purged_extgstates) == 2
    assert "P1:/F2" in rc.purged_fonts
    assert rep.verification.max_mse == 0.0

    with pikepdf.open(io.BytesIO(clean_bytes)) as p:
        res = p.pages[0].obj["/Resources"]
        assert "/ExtGState" not in res
        assert "/F2" not in res["/Font"]
        assert "Melissa Statement Page 1" in extract_text(io.BytesIO(clean_bytes))


def test_v3_concatenated_contents_array_guard():
    """State set at end of Stream 1 used in Stream 2 must NEVER be pruned."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    gs_vis = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=1.0, CA=1.0))

    s1 = pdf.make_stream(b"/gs_vis gs\n0 0 1 rg")
    s2 = pdf.make_stream(b"BT /F1 14 Tf 1 0 0 1 72 700 Tm (Blue Text In Stream 2) Tj ET")
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=font),
            ExtGState=pikepdf.Dictionary(gs_vis=gs_vis),
        ),
        Contents=pikepdf.Array([s1, s2]),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    raw = _pdf_to_bytes(pdf)

    clean_bytes, rep = clean_residual_pdf(raw, options=SanitizeOptions(policy_acknowledged=True))
    assert rep.residual_cleanup.pruned_dead_state_ops == 0
    assert len(rep.residual_cleanup.purged_extgstates) == 0
    if rep.verification.executed:
        assert rep.verification.max_mse == 0.0
    assert "Blue Text In Stream 2" in extract_text(io.BytesIO(clean_bytes))


def test_v3_unified_pipeline_purges_all_watermark_resources():
    raw = build_visions_dual_layer_pdf(pages=2)
    clean_bytes, rep = sanitize_pdf(raw, options=SanitizeOptions(policy_acknowledged=True))

    assert rep.removed_text_blocks == 18
    assert rep.removed_image_invocations == 32
    assert rep.verification.all_passed is True

    with pikepdf.open(io.BytesIO(clean_bytes)) as p:
        for page in p.pages:
            res = page.obj["/Resources"]
            assert list(res["/ExtGState"].keys()) == ["/gs_vis"]
            assert list(res["/Font"].keys()) == ["/F1"]
            assert list(res["/XObject"].keys()) == ["/ImLogo"]


def test_api_clean_residual_endpoint():
    session_store.clear_all()
    client = TestClient(app)
    raw = _build_melissa_noop_qq_and_tail_pdf()

    r_sess = client.post(
        "/api/v1/sessions",
        files={"file": ("melissa.pdf", raw, "application/pdf")},
    )
    assert r_sess.status_code == 200
    sid = r_sess.json()["session_id"]

    r_clean = client.post(
        f"/api/v1/sessions/{sid}/clean-residual",
        json={"policy_acknowledged": True},
    )
    assert r_clean.status_code == 200
    data = r_clean.json()
    assert data["sanitized_ready"] is True
    assert data["report"]["residual_cleanup"]["collapsed_empty_qQ_scopes"] == 16
    assert data["report"]["residual_cleanup"]["pruned_dead_state_ops"] == 4
    assert data["report"]["verification"]["max_mse"] == 0.0
    session_store.clear_all()
