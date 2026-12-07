"""v2.0 Dual-Layer Semi-Transparent Text & Image XObject Watermark Tests (Visions Profile)."""

from __future__ import annotations

import io

import numpy as np
import pikepdf
import pypdfium2 as pdfium
from pdfminer.high_level import extract_text

from pdf_zowis import (
    ClassificationType,
    SanitizeOptions,
    inspect_pdf,
    sanitize_pdf,
    xray_pdf,
)
from tests.fixtures import build_visions_dual_layer_pdf


def test_visions_dual_layer_detection_and_sanitization():
    pdf_bytes = build_visions_dual_layer_pdf(pages=3)
    rep = inspect_pdf(pdf_bytes, document_name="Visions_Statement.pdf")

    assert rep.page_count == 3
    assert rep.findings_summary.classification == ClassificationType.DUAL_LAYER_TEXT_AND_IMAGE_WATERMARK
    # 9 multiline text blocks/page * 3 pages = 27
    assert rep.findings_summary.zero_opacity_watermarks_count == 27
    # 16 image tiles/page * 3 pages = 48 (/ImLogo is NOT flagged)
    assert rep.findings_summary.image_watermarks_count == 48
    assert rep.findings_summary.unique_image_xobjects == ["/Im2"]
    assert "Submitted to Birkin Capital 12/03/2026 Ref 2244616" in rep.findings_summary.unique_payloads

    clean_bytes, s_rep = sanitize_pdf(
        pdf_bytes,
        options=SanitizeOptions(policy_acknowledged=True),
        document_name="Visions_Statement.pdf",
    )

    assert s_rep.removed_text_blocks == 27
    assert s_rep.removed_image_invocations == 48
    assert s_rep.removed_image_xobjects == ["/Im2"]
    assert s_rep.verification.executed is True
    assert s_rep.verification.mode == "masked"
    assert s_rep.verification.all_passed is True
    assert s_rep.verification.max_mse == 0.0
    assert s_rep.verification.max_global_mse > 0.0
    assert s_rep.verification.min_ssim == 1.0

    # Legitimate body text and /ImLogo remain intact; watermarks and /Im2 purged
    extracted = extract_text(io.BytesIO(clean_bytes))
    assert "Submitted to Birkin Capital" not in extracted
    assert "Ref 2244616" not in extracted
    assert "Bank Statement Balance: $12,345.67 - Page 1" in extracted
    assert "Bank Statement Balance: $12,345.67 - Page 3" in extracted

    with pikepdf.open(io.BytesIO(clean_bytes)) as clean_pdf:
        for page in clean_pdf.pages:
            xobjs = page.obj["/Resources"]["/XObject"]
            assert "/ImLogo" in xobjs
            assert "/Im2" not in xobjs


def test_visions_independent_layer_toggles():
    pdf_bytes = build_visions_dual_layer_pdf(pages=1)

    # Remove ONLY Layer B (Images), keep Layer A (Text)
    clean_img_only, rep_img = sanitize_pdf(
        pdf_bytes,
        options=SanitizeOptions(
            policy_acknowledged=True,
            remove_text_watermarks=False,
            remove_image_watermarks=True,
        ),
    )
    assert rep_img.removed_text_blocks == 0
    assert rep_img.removed_image_invocations == 16
    assert rep_img.verification.all_passed is True
    assert "Submitted to Birkin Capital" in extract_text(io.BytesIO(clean_img_only))

    # Remove ONLY Layer A (Text), keep Layer B (Images)
    clean_txt_only, rep_txt = sanitize_pdf(
        pdf_bytes,
        options=SanitizeOptions(
            policy_acknowledged=True,
            remove_text_watermarks=True,
            remove_image_watermarks=False,
        ),
    )
    assert rep_txt.removed_text_blocks == 9
    assert rep_txt.removed_image_invocations == 0
    assert rep_txt.verification.all_passed is True
    assert "Submitted to Birkin Capital" not in extract_text(io.BytesIO(clean_txt_only))
    with pikepdf.open(io.BytesIO(clean_txt_only)) as p:
        assert "/Im2" in p.pages[0].obj["/Resources"]["/XObject"]


def test_visions_xray_highlights_both_layers():
    pdf_bytes = build_visions_dual_layer_pdf(pages=1)
    xray_bytes, rep = xray_pdf(pdf_bytes)
    assert rep.findings_summary.zero_opacity_watermarks_count == 9
    assert rep.findings_summary.image_watermarks_count == 16

    doc_orig = pdfium.PdfDocument(pdf_bytes)
    doc_xray = pdfium.PdfDocument(xray_bytes)
    try:
        arr_o = doc_orig[0].render(scale=1.0).to_numpy()
        arr_x = doc_xray[0].render(scale=1.0).to_numpy()
        assert float(np.mean((arr_o.astype(np.float64) - arr_x.astype(np.float64)) ** 2)) > 1.0
    finally:
        doc_orig.close()
        doc_xray.close()
