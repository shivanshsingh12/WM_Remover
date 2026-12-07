"""High-level PDF-ZOWIS Core SDK orchestration: inspect_pdf, xray_pdf, sanitize_pdf."""

from __future__ import annotations

import io
from collections import defaultdict
from pathlib import Path
from typing import Any

import pikepdf

from pdf_zowis.audit import record_audit_event, sha256_digest
from pdf_zowis.auxiliary import inspect_auxiliary, sanitize_auxiliary
from pdf_zowis.classifier import classify_candidates
from pdf_zowis.models import (
    ClassificationType,
    DetailedOccurrence,
    FindingsSummary,
    ImageBlockCandidate,
    ImageOccurrence,
    InspectionReport,
    ResidualCleanupReport,
    SanitizeOptions,
    SanitizeReport,
    TextBlockCandidate,
    VerificationResult,
)
from pdf_zowis.preflight import (
    PolicyNotAcknowledgedError,
    SignedPdfBlockedError,
    VisualVerificationFailedError,
    open_pdf_bytes,
    run_preflight,
)
from pdf_zowis.residual_cleaner import clean_residual_configurations_on_page
from pdf_zowis.stream_engine import (
    apply_xray_to_pdf,
    build_watermark_mask_pdf,
    inspect_pdf_streams,
    sanitize_pdf_streams,
)
from pdf_zowis.verifier import verify_masked_equivalence, verify_visual_equivalence


def _build_detailed_occurrences(
    candidates: list[TextBlockCandidate],
) -> list[DetailedOccurrence]:
    """Group detected text candidates per page & signature while preserving exact counts."""
    grouped: dict[tuple[Any, ...], list[TextBlockCandidate]] = defaultdict(list)
    for c in candidates:
        key = (
            c.page,
            c.ext_gstate_id,
            c.fill_opacity_ca,
            c.stroke_opacity_CA,
            c.text_render_mode_Tr,
            c.font_id,
            c.font_size_pt,
            c.color_hex,
            c.rotation_deg,
            c.decoded_text,
            c.classification,
            c.source_type,
            c.xobject_name,
            c.is_ocr_protected,
            c.has_transparent_smask,
        )
        grouped[key].append(c)

    occurrences: list[DetailedOccurrence] = []
    for key, group in grouped.items():
        (
            page,
            ext_gs,
            ca,
            CA,
            tr,
            font_id,
            font_size,
            color_hex,
            rot,
            text,
            classification,
            source_type,
            xobj_name,
            is_ocr_protected,
            has_smask,
        ) = key
        occurrences.append(
            DetailedOccurrence(
                page=page,
                ext_gstate_id=ext_gs,
                fill_opacity_ca=ca,
                stroke_opacity_CA=CA,
                text_render_mode_Tr=tr,
                font_id=font_id,
                font_size_pt=font_size,
                color_hex=color_hex,
                rotation_deg=rot,
                instances_on_page=len(group),
                decoded_text=text,
                classification=classification,
                source_type=source_type,
                xobject_name=xobj_name,
                is_ocr_protected=is_ocr_protected,
                has_transparent_smask=has_smask,
            )
        )
    occurrences.sort(key=lambda o: (o.page, o.decoded_text))
    return occurrences


def _build_image_occurrences(
    image_candidates: list[ImageBlockCandidate],
) -> list[ImageOccurrence]:
    """Group detected Layer B Image XObject watermark candidates per page & signature."""
    grouped: dict[tuple[Any, ...], list[ImageBlockCandidate]] = defaultdict(list)
    for img in image_candidates:
        key = (
            img.page,
            img.xobject_name,
            img.ext_gstate_id,
            img.fill_opacity_ca,
            img.has_smask,
            img.width,
            img.height,
            img.rotation_deg,
            img.source_type,
            img.parent_xobject_name,
        )
        grouped[key].append(img)

    out: list[ImageOccurrence] = []
    for key, group in grouped.items():
        (
            page,
            xobj_name,
            ext_gs,
            ca,
            has_smask,
            w,
            h,
            rot,
            source_type,
            parent_xobj,
        ) = key
        out.append(
            ImageOccurrence(
                page=page,
                xobject_name=xobj_name,
                ext_gstate_id=ext_gs,
                fill_opacity_ca=ca,
                has_smask=has_smask,
                width=w,
                height=h,
                rotation_deg=rot,
                instances_on_page=len(group),
                source_type=source_type,
                parent_xobject_name=parent_xobj,
                classification=ClassificationType.TILED_IMAGE_WATERMARK,
            )
        )
    out.sort(key=lambda o: (o.page, o.xobject_name))
    return out


def _inspect_open_pdf(
    pdf: pikepdf.Pdf,
    pdf_bytes: bytes,
    document_name: str,
    alpha_threshold: float = 0.65,
    max_image_alpha: float = 0.85,
    min_text_tiles_per_page: int = 2,
    min_image_tiles_per_page: int = 2,
    diagonal_angle_min: float = 15.0,
    diagonal_angle_max: float = 75.0,
) -> InspectionReport:
    preflight = run_preflight(pdf_bytes, pdf)
    stream_res = inspect_pdf_streams(
        pdf,
        alpha_threshold=alpha_threshold,
        max_image_alpha=max_image_alpha,
        min_image_tiles_per_page=min_image_tiles_per_page,
        diagonal_angle_min=diagonal_angle_min,
        diagonal_angle_max=diagonal_angle_max,
    )
    overall_class, ocr_risk = classify_candidates(
        candidates=stream_res.candidates,
        image_candidates=stream_res.image_candidates,
        page_stats=stream_res.page_stats,
        page_count=preflight.page_count,
        alpha_threshold=alpha_threshold,
        min_text_tiles_per_page=min_text_tiles_per_page,
        diagonal_angle_min=diagonal_angle_min,
        diagonal_angle_max=diagonal_angle_max,
    )

    watermark_cands = [c for c in stream_res.candidates if not c.is_ocr_protected]
    ocr_cands = [c for c in stream_res.candidates if c.is_ocr_protected]
    unique_payloads: list[str] = []
    for c in watermark_cands:
        if c.decoded_text and c.decoded_text not in unique_payloads:
            unique_payloads.append(c.decoded_text)

    unique_imgs: list[str] = []
    for img in stream_res.image_candidates:
        if img.xobject_name not in unique_imgs:
            unique_imgs.append(img.xobject_name)

    occurrences = _build_detailed_occurrences(stream_res.candidates)
    image_occurrences = _build_image_occurrences(stream_res.image_candidates)
    aux = inspect_auxiliary(pdf)

    return InspectionReport(
        document_name=document_name,
        page_count=preflight.page_count,
        pdf_version=preflight.pdf_version,
        is_encrypted=preflight.is_encrypted,
        is_digitally_signed=preflight.is_digitally_signed,
        signature_fields=preflight.signature_fields,
        has_incremental_updates=preflight.has_incremental_updates,
        findings_summary=FindingsSummary(
            zero_opacity_watermarks_count=len(watermark_cands),
            image_watermarks_count=len(stream_res.image_candidates),
            ocr_protected_blocks_count=len(ocr_cands),
            unique_payloads=unique_payloads,
            unique_image_xobjects=unique_imgs,
            classification=overall_class,
            ocr_layer_risk=ocr_risk,
        ),
        detailed_occurrences=occurrences,
        image_occurrences=image_occurrences,
        auxiliary_findings=aux,
        candidates=stream_res.candidates,
        image_candidates=stream_res.image_candidates,
    )


def inspect_pdf(
    source: bytes | str | Path,
    *,
    document_name: str | None = None,
    alpha_threshold: float = 0.65,
    max_image_alpha: float = 0.85,
    password: str | None = None,
    audit_log_path: Path | None = None,
) -> InspectionReport:
    """Inspect a PDF document and return a full forensic InspectionReport."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        pdf_bytes = path.read_bytes()
        name = document_name or path.name
    else:
        pdf_bytes = source
        name = document_name or "document.pdf"

    with open_pdf_bytes(pdf_bytes, password=password) as pdf:
        report = _inspect_open_pdf(
            pdf,
            pdf_bytes,
            name,
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
        )

    record_audit_event(
        action="inspect",
        document_name=name,
        doc_sha256=sha256_digest(pdf_bytes),
        policy_acknowledged=True,
        details={
            "page_count": report.page_count,
            "watermarks_detected": report.findings_summary.zero_opacity_watermarks_count,
            "image_watermarks_detected": report.findings_summary.image_watermarks_count,
            "ocr_protected": report.findings_summary.ocr_protected_blocks_count,
            "is_digitally_signed": report.is_digitally_signed,
        },
        log_path=audit_log_path,
    )
    return report


def xray_pdf(
    source: bytes | str | Path,
    *,
    document_name: str | None = None,
    alpha_threshold: float = 0.65,
    max_image_alpha: float = 0.85,
    include_ocr_protected: bool = False,
    password: str | None = None,
) -> tuple[bytes, InspectionReport]:
    """Return an in-memory X-Ray PDF highlighting detected text & image watermarks in #FF0055."""
    if isinstance(source, (str, Path)):
        path = Path(source)
        pdf_bytes = path.read_bytes()
        name = document_name or path.name
    else:
        pdf_bytes = source
        name = document_name or "document.pdf"

    with open_pdf_bytes(pdf_bytes, password=password) as pdf:
        report = _inspect_open_pdf(
            pdf,
            pdf_bytes,
            name,
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
        )
        flagged_by_page: dict[int, set[int]] = defaultdict(set)
        for cand in report.candidates:
            if cand.is_ocr_protected and not include_ocr_protected:
                continue
            flagged_by_page[cand.page].add(cand.block_index)

        flagged_images_by_page: dict[int, set[int]] = defaultdict(set)
        for img in report.image_candidates:
            flagged_images_by_page[img.page].add(img.op_index)

        if flagged_by_page or flagged_images_by_page:
            apply_xray_to_pdf(pdf, flagged_by_page, flagged_images_by_page)

        out_buf = io.BytesIO()
        pdf.save(out_buf, compress_streams=True, linearize=False)
        return out_buf.getvalue(), report


def sanitize_pdf(
    source: bytes | str | Path,
    *,
    options: SanitizeOptions | None = None,
    document_name: str | None = None,
    audit_log_path: Path | None = None,
) -> tuple[bytes, SanitizeReport]:
    """Sanitize targeted Layer A text & Layer B Image XObjects and run visual verification gate."""
    opts = options or SanitizeOptions()
    if not opts.policy_acknowledged:
        raise PolicyNotAcknowledgedError(
            "Authorized-use policy acknowledgment is required prior to document sanitization."
        )

    if isinstance(source, (str, Path)):
        path = Path(source)
        pdf_bytes = path.read_bytes()
        name = document_name or path.name
    else:
        pdf_bytes = source
        name = document_name or "document.pdf"

    warnings: list[str] = []

    with open_pdf_bytes(pdf_bytes, password=opts.password) as pdf:
        report_before = _inspect_open_pdf(
            pdf,
            pdf_bytes,
            name,
            alpha_threshold=opts.alpha_threshold,
            max_image_alpha=opts.max_image_alpha,
            min_text_tiles_per_page=opts.min_text_tiles_per_page,
            min_image_tiles_per_page=opts.min_image_tiles_per_page,
            diagonal_angle_min=opts.diagonal_angle_min,
            diagonal_angle_max=opts.diagonal_angle_max,
        )

        if report_before.is_digitally_signed and not opts.confirm_invalidate_signature:
            raise SignedPdfBlockedError(
                f"Document '{name}' contains cryptographic digital signatures "
                f"({', '.join(report_before.signature_fields) or 'Perms lock'}). "
                "Modifying streams will invalidate verification. Pass confirm_invalidate_signature=True to proceed."
            )

        if report_before.is_digitally_signed:
            warnings.append(
                "Cryptographic signature present: sanitization invalidated existing digital signature(s)."
            )

        stream_stats = sanitize_pdf_streams(
            pdf,
            report_before.candidates,
            report_before.image_candidates,
            opts,
        )
        rem_annots, rem_ocgs, scrubbed_meta, aux_pages = sanitize_auxiliary(pdf, opts)
        modified_pages = sorted(stream_stats.modified_pages | aux_pages)

        if opts.prune_orphan_resources:
            try:
                pdf.remove_unreferenced_resources()
            except Exception as exc:
                warnings.append(f"Partial resource pruning skipped: {exc}")

        out_buf = io.BytesIO()
        pdf.save(
            out_buf,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            linearize=False,
        )
        sanitized_bytes = out_buf.getvalue()

    with open_pdf_bytes(sanitized_bytes) as clean_pdf:
        report_after = _inspect_open_pdf(
            clean_pdf,
            sanitized_bytes,
            name,
            alpha_threshold=opts.alpha_threshold,
            max_image_alpha=opts.max_image_alpha,
            min_text_tiles_per_page=opts.min_text_tiles_per_page,
            min_image_tiles_per_page=opts.min_image_tiles_per_page,
            diagonal_angle_min=opts.diagonal_angle_min,
            diagonal_angle_max=opts.diagonal_angle_max,
        )

    verification = VerificationResult(executed=False, dpi=opts.verify_dpi)
    if opts.verify_visual_gate and modified_pages:
        if opts.verification_mode == "strict":
            effective_mode = "strict"
        elif opts.verification_mode == "masked":
            effective_mode = "masked"
        else:
            # Auto: strict global MSE==0 for v1.0 zero-opacity text-only runs;
            # masked safe-zone MSE_safe==0 when semi-transparent (>0.05) or image watermarks were removed
            has_visible_removal = (
                stream_stats.removed_image_invocations > 0
                or any(
                    c.fill_opacity_ca > 0.05 and c.text_render_mode_Tr != 3
                    for c in report_before.candidates
                    if c.block_index in stream_stats.removed_blocks_by_page.get(c.page, set())
                )
            )
            effective_mode = "masked" if has_visible_removal else "strict"

        if effective_mode == "masked":
            with open_pdf_bytes(pdf_bytes, password=opts.password) as mask_pdf:
                build_watermark_mask_pdf(
                    mask_pdf,
                    stream_stats.removed_blocks_by_page,
                    stream_stats.removed_images_by_page,
                )
                mask_buf = io.BytesIO()
                mask_pdf.save(mask_buf, compress_streams=True, linearize=False)
                mask_bytes = mask_buf.getvalue()

            verification = verify_masked_equivalence(
                original_pdf_bytes=pdf_bytes,
                sanitized_pdf_bytes=sanitized_bytes,
                mask_pdf_bytes=mask_bytes,
                pages_to_check=modified_pages,
                dpi=opts.verify_dpi,
                password=opts.password,
            )
        else:
            verification = verify_visual_equivalence(
                original_pdf_bytes=pdf_bytes,
                sanitized_pdf_bytes=sanitized_bytes,
                pages_to_check=modified_pages,
                dpi=opts.verify_dpi,
                password=opts.password,
            )

        if not verification.all_passed and not opts.allow_visual_diff:
            record_audit_event(
                action="sanitize_rollback_mse_failed",
                document_name=name,
                doc_sha256=sha256_digest(pdf_bytes),
                policy_acknowledged=opts.policy_acknowledged,
                details={
                    "mode": verification.mode,
                    "max_mse": verification.max_mse,
                    "min_ssim": verification.min_ssim,
                },
                log_path=audit_log_path,
            )
            raise VisualVerificationFailedError(
                f"Visible content verification gate ({verification.mode}) failed "
                f"(max MSE={verification.max_mse}, min SSIM={verification.min_ssim}). "
                "Rolled back sanitization."
            )
        if not verification.all_passed and opts.allow_visual_diff:
            warnings.append(
                f"Visual diff allowed by override (max MSE={verification.max_mse}, min SSIM={verification.min_ssim})."
            )

    sanitize_report = SanitizeReport(
        document_name=name,
        sanitized=True,
        removed_text_blocks=stream_stats.removed_text_blocks,
        removed_image_invocations=stream_stats.removed_image_invocations,
        removed_image_xobjects=sorted(stream_stats.removed_image_xobjects),
        removed_form_xobject_invocations=stream_stats.removed_form_xobject_invocations,
        sanitized_form_xobjects=stream_stats.sanitized_form_xobjects,
        removed_annotations=rem_annots,
        removed_ocgs=rem_ocgs,
        scrubbed_metadata_keys=scrubbed_meta,
        pruned_ext_gstates=stream_stats.pruned_ext_gstates,
        pruned_fonts=stream_stats.pruned_fonts,
        pruned_xobjects=stream_stats.pruned_xobjects,
        residual_cleanup=stream_stats.residual_cleanup,
        modified_pages=modified_pages,
        verification=verification,
        warnings=warnings,
        report_before=report_before,
        report_after=report_after,
    )

    record_audit_event(
        action="sanitize",
        document_name=name,
        doc_sha256=sha256_digest(pdf_bytes),
        policy_acknowledged=opts.policy_acknowledged,
        details={
            "removed_text_blocks": sanitize_report.removed_text_blocks,
            "removed_image_invocations": sanitize_report.removed_image_invocations,
            "removed_form_xobjects": sanitize_report.removed_form_xobject_invocations,
            "sanitized_form_xobjects": sanitize_report.sanitized_form_xobjects,
            "removed_annotations": rem_annots,
            "removed_ocgs": rem_ocgs,
            "verification_mode": verification.mode,
            "max_mse": verification.max_mse,
            "min_ssim": verification.min_ssim,
        },
        log_path=audit_log_path,
    )

    return sanitized_bytes, sanitize_report


def clean_residual_pdf(
    source: bytes | str | Path,
    *,
    options: SanitizeOptions | None = None,
    document_name: str | None = None,
    audit_log_path: Path | None = None,
) -> tuple[bytes, SanitizeReport]:
    """Standalone v3.0 Dead-State Elimination & Resource Purge on an already-sanitized PDF."""
    opts = options or SanitizeOptions(policy_acknowledged=True)
    if not opts.policy_acknowledged:
        raise PolicyNotAcknowledgedError(
            "Authorized-use policy acknowledgment is required prior to residual cleanup."
        )

    if isinstance(source, (str, Path)):
        path = Path(source)
        pdf_bytes = path.read_bytes()
        name = document_name or path.name
    else:
        pdf_bytes = source
        name = document_name or "document.pdf"

    warnings: list[str] = []
    residual_report = ResidualCleanupReport()
    modified_pages: list[int] = []

    with open_pdf_bytes(pdf_bytes, password=opts.password) as pdf:
        preflight = run_preflight(pdf_bytes, pdf)
        if preflight.is_digitally_signed and not opts.confirm_invalidate_signature:
            raise SignedPdfBlockedError(
                f"Document '{name}' contains cryptographic digital signatures "
                f"({', '.join(preflight.signature_fields) or 'Perms lock'}). "
                "Pass confirm_invalidate_signature=True to proceed."
            )

        for page_num, page in enumerate(pdf.pages, start=1):
            if opts.page_range is not None and page_num not in opts.page_range:
                continue
            if clean_residual_configurations_on_page(pdf, page, page_num, residual_report):
                modified_pages.append(page_num)

        try:
            pdf.remove_unreferenced_resources()
        except Exception as exc:
            warnings.append(f"Partial resource pruning skipped: {exc}")

        out_buf = io.BytesIO()
        pdf.save(
            out_buf,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
            linearize=False,
        )
        cleaned_bytes = out_buf.getvalue()

    verification = VerificationResult(executed=False, mode="strict", dpi=opts.verify_dpi)
    if opts.verify_visual_gate and modified_pages:
        verification = verify_visual_equivalence(
            original_pdf_bytes=pdf_bytes,
            sanitized_pdf_bytes=cleaned_bytes,
            pages_to_check=modified_pages,
            dpi=opts.verify_dpi,
            password=opts.password,
        )
        if not verification.all_passed and not opts.allow_visual_diff:
            raise VisualVerificationFailedError(
                f"Residual cleanup strict verification gate failed "
                f"(max MSE={verification.max_mse}, min SSIM={verification.min_ssim})."
            )

    sanitize_report = SanitizeReport(
        document_name=name,
        sanitized=True,
        pruned_ext_gstates=len(residual_report.purged_extgstates),
        pruned_fonts=len(residual_report.purged_fonts),
        pruned_xobjects=len(residual_report.purged_xobjects),
        residual_cleanup=residual_report,
        modified_pages=modified_pages,
        verification=verification,
        warnings=warnings,
    )

    record_audit_event(
        action="clean_residual",
        document_name=name,
        doc_sha256=sha256_digest(pdf_bytes),
        policy_acknowledged=opts.policy_acknowledged,
        details={
            "collapsed_qQ": residual_report.collapsed_empty_qQ_scopes,
            "collapsed_BT": residual_report.collapsed_empty_BT_blocks,
            "pruned_dead_ops": residual_report.pruned_dead_state_ops,
            "purged_extgstates": len(residual_report.purged_extgstates),
            "max_mse": verification.max_mse,
        },
        log_path=audit_log_path,
    )

    return cleaned_bytes, sanitize_report
