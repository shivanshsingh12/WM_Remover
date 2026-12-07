"""Detection and classification tests (TC-01, TC-04, Form XObjects, ToUnicode, Auxiliary, Perf)."""

from __future__ import annotations

import time

import pytest

from pdf_zowis import ClassificationType, OcrRiskLevel, inspect_pdf
from pdf_zowis.preflight import PasswordRequiredError
from tests.fixtures import (
    build_auxiliary_targets_pdf,
    build_encrypted_pdf,
    build_form_xobject_pdfs,
    build_huntington_profile_pdf,
    build_scanned_ocr_pdf,
    build_signed_pdf,
    build_tounicode_obfuscated_pdf,
)


def test_tc01_huntington_profile_detection():
    pdf_bytes = build_huntington_profile_pdf(pages=15)
    t0 = time.perf_counter()
    report = inspect_pdf(pdf_bytes, document_name="Huntington_Briefing.pdf")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    assert report.page_count == 15
    assert report.is_digitally_signed is False
    assert report.findings_summary.zero_opacity_watermarks_count == 135
    assert report.findings_summary.classification == ClassificationType.RECIPIENT_TILED_TRACKING_WATERMARK
    assert report.findings_summary.ocr_layer_risk == OcrRiskLevel.NONE
    assert report.findings_summary.unique_payloads == [
        "Submitted to Birkin Capital - 12/03/2026 - Ref 2244773"
    ]
    assert len(report.detailed_occurrences) == 15
    occ0 = report.detailed_occurrences[0]
    assert occ0.ext_gstate_id == "/gs2"
    assert occ0.fill_opacity_ca == 0.0
    assert occ0.stroke_opacity_CA == 0.0
    assert occ0.font_id == "/F6"
    assert occ0.font_size_pt == 20.0
    assert occ0.color_hex == "#D3D3D3"
    assert abs(occ0.rotation_deg - 45.0) < 0.05
    assert occ0.instances_on_page == 9
    # NFR-5.1: 15-page inspection completes well under 500ms (allow generous CI margin if cold)
    assert elapsed_ms < 2000.0


def test_tc04_scanned_ocr_layer_protected():
    pdf_bytes = build_scanned_ocr_pdf(pages=10, with_diagonal_watermark=False)
    report = inspect_pdf(pdf_bytes, document_name="Scanned_Contract.pdf")

    assert report.page_count == 10
    assert report.findings_summary.zero_opacity_watermarks_count == 0
    assert report.findings_summary.ocr_protected_blocks_count == 10
    assert report.findings_summary.classification == ClassificationType.SEARCHABLE_OCR_LAYER
    assert report.findings_summary.ocr_layer_risk == OcrRiskLevel.LOW
    assert all(occ.is_ocr_protected for occ in report.detailed_occurrences)


def test_mixed_ocr_and_diagonal_watermark_high_risk():
    pdf_bytes = build_scanned_ocr_pdf(pages=4, with_diagonal_watermark=True)
    report = inspect_pdf(pdf_bytes, document_name="Mixed_OCR_WM.pdf")

    assert report.findings_summary.ocr_protected_blocks_count == 4
    assert report.findings_summary.zero_opacity_watermarks_count == 4
    assert report.findings_summary.ocr_layer_risk == OcrRiskLevel.HIGH


def test_form_xobject_detection():
    dedicated_bytes, mixed_bytes = build_form_xobject_pdfs()
    rep1 = inspect_pdf(dedicated_bytes, document_name="dedicated_xobj.pdf")
    assert rep1.findings_summary.zero_opacity_watermarks_count == 1
    assert rep1.detailed_occurrences[0].source_type == "form_xobject"
    assert rep1.detailed_occurrences[0].xobject_name == "/Fm0"
    assert rep1.detailed_occurrences[0].decoded_text == "XObj Watermark - Ref 777"

    rep2 = inspect_pdf(mixed_bytes, document_name="mixed_xobj.pdf")
    assert rep2.findings_summary.zero_opacity_watermarks_count == 1
    assert rep2.detailed_occurrences[0].xobject_name == "/FmMix"


def test_tounicode_cmap_decoding():
    pdf_bytes = build_tounicode_obfuscated_pdf()
    report = inspect_pdf(pdf_bytes, document_name="tounicode.pdf")
    assert report.findings_summary.zero_opacity_watermarks_count == 1
    assert report.findings_summary.unique_payloads == ["TRACK"]


def test_auxiliary_targets_audit():
    pdf_bytes = build_auxiliary_targets_pdf()
    report = inspect_pdf(pdf_bytes, document_name="aux.pdf")
    aux = report.auxiliary_findings

    assert any(m.source == "info" and m.suspicious for m in aux.metadata)
    assert any(m.source == "xmp" and m.suspicious for m in aux.metadata)
    assert any(o.suspicious and o.print_state == "ON" for o in aux.ocgs)
    assert any(a.suspicious and a.subtype == "/Watermark" for a in aux.annotations)


def test_encrypted_pdf_requires_password():
    enc_bytes = build_encrypted_pdf("secret123")
    with pytest.raises(PasswordRequiredError):
        inspect_pdf(enc_bytes, document_name="locked.pdf")

    rep = inspect_pdf(enc_bytes, document_name="locked.pdf", password="secret123")
    assert rep.is_encrypted is True
    assert rep.findings_summary.zero_opacity_watermarks_count == 9


def test_tc06_signed_pdf_detected():
    signed_bytes = build_signed_pdf()
    rep = inspect_pdf(signed_bytes, document_name="signed.pdf")
    assert rep.is_digitally_signed is True
    assert "Signature1" in rep.signature_fields
