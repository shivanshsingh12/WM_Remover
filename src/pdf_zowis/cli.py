"""Command-line interface for PDF-ZOWIS."""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

from pdf_zowis.models import InspectionReport, SanitizeOptions
from pdf_zowis.pipeline import clean_residual_pdf, inspect_pdf, sanitize_pdf, xray_pdf
from pdf_zowis.preflight import PdfZowisError


def report_to_markdown(report: InspectionReport) -> str:
    lines = [
        f"# PDF-ZOWIS Forensic Report: {report.document_name}",
        "",
        f"- **Pages:** {report.page_count}",
        f"- **PDF Version:** {report.pdf_version}",
        f"- **Encrypted:** {report.is_encrypted}",
        f"- **Digitally Signed:** {report.is_digitally_signed}"
        + (f" ({', '.join(report.signature_fields)})" if report.signature_fields else ""),
        f"- **Incremental Updates:** {report.has_incremental_updates}",
        f"- **Classification:** `{report.findings_summary.classification.value}`",
        f"- **Text Watermarks (Layer A):** {report.findings_summary.zero_opacity_watermarks_count}",
        f"- **Image Watermarks (Layer B):** {report.findings_summary.image_watermarks_count}",
        f"- **OCR Protected Blocks:** {report.findings_summary.ocr_protected_blocks_count}",
        f"- **OCR Layer Risk:** `{report.findings_summary.ocr_layer_risk.value}`",
        "",
        "## Detailed Occurrences",
        "",
        "| Page | ExtGState | ca | CA | Tr | Font | Size | Color | Rot | Count | Source | Classification | Decoded Text |",
        "| ---: | :--- | ---: | ---: | ---: | :--- | ---: | :--- | ---: | ---: | :--- | :--- | :--- |",
    ]
    for occ in report.detailed_occurrences:
        safe_txt = occ.decoded_text.replace("|", "\\|").replace("\n", " ")
        lines.append(
            f"| {occ.page} | {occ.ext_gstate_id or '-'} | {occ.fill_opacity_ca} | "
            f"{occ.stroke_opacity_CA} | {occ.text_render_mode_Tr} | {occ.font_id or '-'} | "
            f"{occ.font_size_pt} | {occ.color_hex} | {occ.rotation_deg}° | "
            f"{occ.instances_on_page} | {occ.source_type} | {occ.classification.value} | {safe_txt} |"
        )
    return "\n".join(lines) + "\n"


def report_to_csv(report: InspectionReport) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "page",
            "ext_gstate_id",
            "fill_opacity_ca",
            "stroke_opacity_CA",
            "text_render_mode_Tr",
            "font_id",
            "font_size_pt",
            "color_hex",
            "rotation_deg",
            "instances_on_page",
            "source_type",
            "xobject_name",
            "classification",
            "is_ocr_protected",
            "decoded_text",
        ]
    )
    for occ in report.detailed_occurrences:
        writer.writerow(
            [
                occ.page,
                occ.ext_gstate_id or "",
                occ.fill_opacity_ca,
                occ.stroke_opacity_CA,
                occ.text_render_mode_Tr,
                occ.font_id or "",
                occ.font_size_pt,
                occ.color_hex,
                occ.rotation_deg,
                occ.instances_on_page,
                occ.source_type,
                occ.xobject_name or "",
                occ.classification.value,
                occ.is_ocr_protected,
                occ.decoded_text,
            ]
        )
    return buf.getvalue()


def _parse_page_range(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    pages: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo_s, hi_s = part.split("-", 1)
            lo, hi = int(lo_s), int(hi_s)
            pages.extend(range(min(lo, hi), max(lo, hi) + 1))
        else:
            pages.append(int(part))
    return sorted(set(pages))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pdf-zowis",
        description="PDF Zero-Opacity Watermark Inspector & Sanitizer (PDF-ZOWIS)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # inspect
    p_insp = sub.add_parser("inspect", help="Inspect a PDF for zero/semi-transparent text & image watermarks")
    p_insp.add_argument("input", type=Path, help="Input PDF path")
    p_insp.add_argument("--alpha", type=float, default=0.65, help="Max text opacity threshold (default 0.65)")
    p_insp.add_argument("--max-image-alpha", type=float, default=0.85, help="Max image opacity threshold (default 0.85)")
    p_insp.add_argument("--password", default=None, help="Decryption password if encrypted")
    p_insp.add_argument("--format", choices=["json", "markdown", "csv"], default="json")
    p_insp.add_argument("-o", "--output", type=Path, default=None, help="Output report file")

    # xray
    p_xray = sub.add_parser("xray", help="Generate X-Ray preview PDF highlighting hidden watermarks")
    p_xray.add_argument("input", type=Path, help="Input PDF path")
    p_xray.add_argument("-o", "--output", type=Path, required=True, help="Output X-Ray PDF path")
    p_xray.add_argument("--alpha", type=float, default=0.65, help="Max text opacity threshold")
    p_xray.add_argument("--max-image-alpha", type=float, default=0.85, help="Max image opacity threshold")
    p_xray.add_argument("--include-ocr", action="store_true", help="Also highlight OCR-protected text")
    p_xray.add_argument("--password", default=None, help="Decryption password if encrypted")

    # sanitize
    p_san = sub.add_parser("sanitize", help="Sanitize targeted text & image watermarks losslessly")
    p_san.add_argument("input", type=Path, help="Input PDF path")
    p_san.add_argument("-o", "--output", type=Path, required=True, help="Output clean PDF path")
    p_san.add_argument(
        "--acknowledge-policy",
        action="store_true",
        help="Confirm authorized-use governance policy",
    )
    p_san.add_argument("--alpha", type=float, default=0.65, help="Max text opacity threshold")
    p_san.add_argument("--max-image-alpha", type=float, default=0.85, help="Max image opacity threshold")
    p_san.add_argument("--no-text-watermarks", action="store_true", help="Disable Layer A text removal")
    p_san.add_argument("--no-image-watermarks", action="store_true", help="Disable Layer B image removal")
    p_san.add_argument("--verification-mode", choices=["auto", "strict", "masked"], default="auto")
    p_san.add_argument("--exact", default=None, help="Exact decoded text match")
    p_san.add_argument("--regex", default=None, help="Regex filter for decoded text")
    p_san.add_argument("--min-rot", type=float, default=None, help="Minimum abs rotation (deg)")
    p_san.add_argument("--max-rot", type=float, default=None, help="Maximum abs rotation (deg)")
    p_san.add_argument("--pages", default=None, help="1-based pages, e.g. 1-3,5")
    p_san.add_argument("--include-ocr", action="store_true", help="Override OCR layer guard")
    p_san.add_argument("--scrub-metadata", action="store_true", help="Scrub /Info and XMP metadata")
    p_san.add_argument("--no-prune", action="store_true", help="Disable orphan resource pruning")
    p_san.add_argument("--no-verify", action="store_true", help="Skip 150 DPI visual MSE gate")
    p_san.add_argument(
        "--allow-visual-diff",
        action="store_true",
        help="Allow saving even if MSE > 0",
    )
    p_san.add_argument(
        "--confirm-invalidate-signature",
        action="store_true",
        help="Allow sanitizing digitally signed PDFs (invalidates signature)",
    )
    p_san.add_argument("--password", default=None, help="Decryption password if encrypted")
    p_san.add_argument("--report-json", type=Path, default=None, help="Write SanitizeReport JSON")

    # clean-residual (v3.0 standalone DSE & Resource Purge)
    p_res = sub.add_parser(
        "clean-residual",
        help="Run v3.0 Dead-State Elimination & Resource Purge on an already-sanitized PDF",
    )
    p_res.add_argument("input", type=Path, help="Input PDF path")
    p_res.add_argument("-o", "--output", type=Path, required=True, help="Output clean PDF path")
    p_res.add_argument(
        "--acknowledge-policy",
        action="store_true",
        help="Confirm authorized-use governance policy",
    )
    p_res.add_argument("--pages", default=None, help="1-based pages, e.g. 1-3,5")
    p_res.add_argument("--no-verify", action="store_true", help="Skip 150 DPI strict MSE==0.0 gate")
    p_res.add_argument(
        "--confirm-invalidate-signature",
        action="store_true",
        help="Allow cleaning digitally signed PDFs",
    )
    p_res.add_argument("--password", default=None, help="Decryption password if encrypted")

    # serve
    p_srv = sub.add_parser("serve", help="Run local FastAPI web server & UI")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8000)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "inspect":
            report = inspect_pdf(
                args.input,
                alpha_threshold=args.alpha,
                max_image_alpha=args.max_image_alpha,
                password=args.password,
            )
            if args.format == "json":
                rendered = report.model_dump_json(indent=2)
            elif args.format == "markdown":
                rendered = report_to_markdown(report)
            else:
                rendered = report_to_csv(report)
            if args.output:
                args.output.write_text(rendered, encoding="utf-8")
            else:
                print(rendered)
            return 0

        if args.command == "xray":
            xray_bytes, report = xray_pdf(
                args.input,
                alpha_threshold=args.alpha,
                max_image_alpha=args.max_image_alpha,
                include_ocr_protected=args.include_ocr,
                password=args.password,
            )
            args.output.write_bytes(xray_bytes)
            print(
                f"X-Ray PDF written to {args.output} "
                f"({report.findings_summary.zero_opacity_watermarks_count} watermarks highlighted)."
            )
            return 0

        if args.command == "sanitize":
            if args.input.resolve() == args.output.resolve():
                print(
                    "Refusing in-place overwrite of input PDF; specify a distinct -o output path.",
                    file=sys.stderr,
                )
                return 2

            opts = SanitizeOptions(
                alpha_threshold=args.alpha,
                max_image_alpha=args.max_image_alpha,
                remove_text_watermarks=not args.no_text_watermarks,
                remove_image_watermarks=not args.no_image_watermarks,
                verification_mode=args.verification_mode,
                exact_text=args.exact,
                regex_pattern=args.regex,
                min_rotation_deg=args.min_rot,
                max_rotation_deg=args.max_rot,
                page_range=_parse_page_range(args.pages),
                include_ocr_protected=args.include_ocr,
                scrub_metadata=args.scrub_metadata,
                prune_orphan_resources=not args.no_prune,
                verify_visual_gate=not args.no_verify,
                allow_visual_diff=args.allow_visual_diff,
                confirm_invalidate_signature=args.confirm_invalidate_signature,
                policy_acknowledged=args.acknowledge_policy,
                password=args.password,
            )
            clean_bytes, s_report = sanitize_pdf(args.input, options=opts)
            args.output.write_bytes(clean_bytes)
            if args.report_json:
                args.report_json.write_text(s_report.model_dump_json(indent=2), encoding="utf-8")
            print(
                f"Sanitized PDF written to {args.output}: "
                f"removed {s_report.removed_text_blocks} text blocks, "
                f"{s_report.removed_image_invocations} image invocations, "
                f"{s_report.removed_form_xobject_invocations} Form XObjects; "
                f"gate={s_report.verification.mode} max MSE={s_report.verification.max_mse}, min SSIM={s_report.verification.min_ssim}."
            )
            return 0

        if args.command == "clean-residual":
            if args.input.resolve() == args.output.resolve():
                print(
                    "Refusing in-place overwrite of input PDF; specify a distinct -o output path.",
                    file=sys.stderr,
                )
                return 2
            opts = SanitizeOptions(
                page_range=_parse_page_range(args.pages),
                verify_visual_gate=not args.no_verify,
                confirm_invalidate_signature=args.confirm_invalidate_signature,
                policy_acknowledged=args.acknowledge_policy,
                password=args.password,
            )
            clean_bytes, r_report = clean_residual_pdf(args.input, options=opts)
            args.output.write_bytes(clean_bytes)
            rc = r_report.residual_cleanup
            print(
                f"Residual cleanup written to {args.output}: "
                f"collapsed {rc.collapsed_empty_BT_blocks} BT..ET, "
                f"{rc.collapsed_empty_qQ_scopes} q..Q scopes, "
                f"pruned {rc.pruned_dead_state_ops} dead ops, "
                f"purged {len(rc.purged_extgstates)} ExtGStates, {len(rc.purged_fonts)} Fonts; "
                f"max MSE={r_report.verification.max_mse}."
            )
            return 0

        if args.command == "serve":
            import uvicorn

            uvicorn.run("pdf_zowis.api.app:app", host=args.host, port=args.port, reload=False)
            return 0
    except PdfZowisError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
