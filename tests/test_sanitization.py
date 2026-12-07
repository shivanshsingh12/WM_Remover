"""Sanitization, state-safety, X-Ray, and visual verification tests (TC-02..TC-06+)."""

from __future__ import annotations

import io

import numpy as np
import pypdfium2 as pdfium
import pytest
from pdfminer.high_level import extract_text

from pdf_zowis import SanitizeOptions, inspect_pdf, sanitize_pdf, xray_pdf
from pdf_zowis.preflight import (
    PolicyNotAcknowledgedError,
    SignedPdfBlockedError,
    VisualVerificationFailedError,
)
from tests.fixtures import (
    build_auxiliary_targets_pdf,
    build_form_xobject_pdfs,
    build_huntington_profile_pdf,
    build_incremental_watermark_pdf,
    build_scanned_ocr_pdf,
    build_shared_graphics_state_pdf,
    build_signed_pdf,
)


def test_tc02_lossless_stream_sanitization_and_mse_zero():
    pdf_bytes = build_huntington_profile_pdf(pages=15)
    opts = SanitizeOptions(policy_acknowledged=True)
    clean_bytes, s_report = sanitize_pdf(
        pdf_bytes, options=opts, document_name="Huntington_Briefing.pdf"
    )

    assert s_report.sanitized is True
    assert s_report.removed_text_blocks == 135
    assert s_report.pruned_ext_gstates == 15
    assert s_report.verification.executed is True
    assert s_report.verification.all_passed is True
    assert s_report.verification.max_mse == 0.0
    assert s_report.verification.min_ssim == 1.0
    assert s_report.report_after is not None
    assert s_report.report_after.findings_summary.zero_opacity_watermarks_count == 0

    extracted = extract_text(io.BytesIO(clean_bytes))
    assert "Submitted to Birkin Capital" not in extracted
    assert "Huntington Financial Briefing - Page 1" in extracted
    assert "Huntington Financial Briefing - Page 15" in extracted


def test_tc03_shared_graphics_state_safety():
    pdf_bytes = build_shared_graphics_state_pdf()
    clean_bytes, s_report = sanitize_pdf(
        pdf_bytes, options=SanitizeOptions(policy_acknowledged=True)
    )

    assert s_report.removed_text_blocks == 1
    assert s_report.verification.max_mse == 0.0
    assert s_report.verification.min_ssim == 1.0

    extracted = extract_text(io.BytesIO(clean_bytes))
    assert "Confidential Recipient Tracking ID 88991" not in extracted
    assert "Visible Body Text Must Remain Identical" in extracted


def test_tc04_ocr_layer_preserved_during_sanitization():
    pdf_bytes = build_scanned_ocr_pdf(pages=4, with_diagonal_watermark=True)
    clean_bytes, s_report = sanitize_pdf(
        pdf_bytes, options=SanitizeOptions(policy_acknowledged=True)
    )

    # Diagonal watermark removed, 4 OCR layers preserved
    assert s_report.removed_text_blocks == 4
    assert s_report.verification.max_mse == 0.0

    extracted = extract_text(io.BytesIO(clean_bytes))
    assert "Rogue Viewer" not in extracted
    assert "Executed Master Services Agreement Section 10" in extracted
    assert "Executed Master Services Agreement Section 40" in extracted


def test_tc05_incremental_save_history_scrub():
    inc_bytes = build_incremental_watermark_pdf()
    rep_before = inspect_pdf(inc_bytes, document_name="incremental.pdf")
    assert rep_before.has_incremental_updates is True
    assert rep_before.findings_summary.zero_opacity_watermarks_count == 1

    clean_bytes, s_report = sanitize_pdf(
        inc_bytes, options=SanitizeOptions(policy_acknowledged=True)
    )
    assert s_report.removed_text_blocks == 1
    assert s_report.report_after is not None
    assert s_report.report_after.has_incremental_updates is False
    assert b"Submitted to Incremental Audit" not in clean_bytes
    assert b"Ref 445566" not in clean_bytes


def test_tc06_signed_pdf_protection_and_override():
    signed_bytes = build_signed_pdf()
    with pytest.raises(SignedPdfBlockedError):
        sanitize_pdf(signed_bytes, options=SanitizeOptions(policy_acknowledged=True))

    clean_bytes, s_report = sanitize_pdf(
        signed_bytes,
        options=SanitizeOptions(
            policy_acknowledged=True,
            confirm_invalidate_signature=True,
        ),
    )
    assert s_report.removed_text_blocks == 9
    assert any("signature" in w.lower() for w in s_report.warnings)
    assert "Signed Doc Watermark" not in extract_text(io.BytesIO(clean_bytes))


def test_policy_acknowledgment_required():
    pdf_bytes = build_huntington_profile_pdf(pages=1)
    with pytest.raises(PolicyNotAcknowledgedError):
        sanitize_pdf(pdf_bytes, options=SanitizeOptions(policy_acknowledged=False))


def test_form_xobject_dedicated_and_mixed_clone_on_write():
    dedicated_bytes, mixed_bytes = build_form_xobject_pdfs()

    clean_ded, rep_ded = sanitize_pdf(
        dedicated_bytes, options=SanitizeOptions(policy_acknowledged=True)
    )
    assert rep_ded.removed_form_xobject_invocations == 1
    assert rep_ded.verification.max_mse == 0.0
    assert "Page Body" in extract_text(io.BytesIO(clean_ded))

    clean_mix, rep_mix = sanitize_pdf(
        mixed_bytes, options=SanitizeOptions(policy_acknowledged=True)
    )
    assert rep_mix.sanitized_form_xobjects == 1
    assert rep_mix.removed_text_blocks == 1
    assert rep_mix.verification.max_mse == 0.0
    extracted_mix = extract_text(io.BytesIO(clean_mix))
    assert "Outer Visible Text" in extracted_mix
    assert "Mixed XObj Watermark" not in extracted_mix


def test_fail_closed_mse_gate_on_near_zero_visible_diff():
    # Near-zero ca=0.04 on dark gray/black produces subtle pixel change; default gate must fail closed
    pdf_bytes = build_huntington_profile_pdf(pages=1, ca=0.04)
    with pytest.raises(VisualVerificationFailedError):
        sanitize_pdf(
            pdf_bytes,
            options=SanitizeOptions(alpha_threshold=0.05, policy_acknowledged=True),
        )

    # Explicit override allows saving
    _clean, rep = sanitize_pdf(
        pdf_bytes,
        options=SanitizeOptions(
            alpha_threshold=0.05,
            policy_acknowledged=True,
            allow_visual_diff=True,
        ),
    )
    assert rep.verification.max_mse > 0.0
    assert any("Visual diff allowed" in w for w in rep.warnings)


def test_xray_mode_renders_hidden_watermark_visibly():
    pdf_bytes = build_huntington_profile_pdf(pages=1)
    xray_bytes, rep = xray_pdf(pdf_bytes, document_name="xray_test.pdf")
    assert rep.findings_summary.zero_opacity_watermarks_count == 9

    doc_orig = pdfium.PdfDocument(pdf_bytes)
    doc_xray = pdfium.PdfDocument(xray_bytes)
    try:
        arr_o = doc_orig[0].render(scale=1.0).to_numpy()
        arr_x = doc_xray[0].render(scale=1.0).to_numpy()
        # X-Ray rendering must visibly alter pixels (crimson #FF0055 overlay)
        assert float(np.mean((arr_o.astype(np.float64) - arr_x.astype(np.float64)) ** 2)) > 0.5
    finally:
        doc_orig.close()
        doc_xray.close()


def test_auxiliary_sanitization_metadata_ocg_annots():
    pdf_bytes = build_auxiliary_targets_pdf()
    clean_bytes, s_rep = sanitize_pdf(
        pdf_bytes,
        options=SanitizeOptions(
            policy_acknowledged=True,
            strip_zero_opacity_annotations=True,
            strip_suspicious_ocgs=True,
            scrub_metadata=True,
        ),
    )
    assert s_rep.removed_annotations == 1
    assert s_rep.removed_ocgs == 1
    assert len(s_rep.scrubbed_metadata_keys) >= 2
    rep_after = inspect_pdf(clean_bytes)
    assert len(rep_after.auxiliary_findings.annotations) == 0
    assert len(rep_after.auxiliary_findings.ocgs) == 0
    assert len(rep_after.auxiliary_findings.metadata) == 0
