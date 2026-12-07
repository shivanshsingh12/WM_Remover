"""Heuristic & rule classification engine for v2.0 dual-layer watermarks + OCR protection."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from pdf_zowis.models import (
    ClassificationType,
    ImageBlockCandidate,
    OcrRiskLevel,
    SanitizeOptions,
    TextBlockCandidate,
)

_NORMALIZE_NUM_RE = re.compile(r"\d+")
_WHITESPACE_RE = re.compile(r"\s+")


@dataclass
class PageContextStats:
    page: int
    has_large_image_xobject: bool = False
    visible_text_blocks: int = 0
    invisible_text_blocks: int = 0


def normalize_payload_signature(text: str) -> str:
    stripped = _WHITESPACE_RE.sub(" ", text).strip()
    return _NORMALIZE_NUM_RE.sub("#", stripped)


def normalized_diagonal_angle(rotation_deg: float) -> float:
    """Normalize rotation angle into [0, 90] degrees so 45°, -45°, 135° all map to 45°."""
    angle = abs(rotation_deg) % 180.0
    return min(angle, 180.0 - angle)


def is_diagonal_angle(
    rotation_deg: float,
    min_deg: float = 15.0,
    max_deg: float = 75.0,
) -> bool:
    norm = normalized_diagonal_angle(rotation_deg)
    return min_deg <= norm <= max_deg


def is_candidate_invisible(
    candidate: TextBlockCandidate,
    alpha_threshold: float = 0.65,
) -> bool:
    """Check whether a BT...ET block satisfies zero/semi-transparent opacity or 3 Tr."""
    if candidate.text_render_mode_Tr == 3:
        return True
    if candidate.has_transparent_smask:
        return True
    if candidate.text_render_mode_Tr == 1:
        return candidate.stroke_opacity_CA <= alpha_threshold
    if candidate.text_render_mode_Tr == 2:
        return (
            candidate.fill_opacity_ca <= alpha_threshold
            and candidate.stroke_opacity_CA <= alpha_threshold
        )
    return candidate.fill_opacity_ca <= alpha_threshold


def classify_candidates(
    candidates: list[TextBlockCandidate],
    image_candidates: list[ImageBlockCandidate],
    page_stats: dict[int, PageContextStats],
    page_count: int,
    alpha_threshold: float = 0.65,
    min_text_tiles_per_page: int = 2,
    diagonal_angle_min: float = 15.0,
    diagonal_angle_max: float = 75.0,
) -> tuple[ClassificationType, OcrRiskLevel]:
    """Classify Layer A (text) & Layer B (image) candidates while protecting OCR and body text."""
    if not candidates and not image_candidates:
        return ClassificationType.NONE, OcrRiskLevel.NONE

    sig_pages: dict[str, set[int]] = {}
    sig_counts: Counter[str] = Counter()
    page_sig_counts: Counter[tuple[int, str]] = Counter()

    for c in candidates:
        sig = normalize_payload_signature(c.decoded_text)
        if sig:
            sig_counts[sig] += 1
            sig_pages.setdefault(sig, set()).add(c.page)
            page_sig_counts[(c.page, sig)] += 1

    ocr_count = 0
    watermark_count = 0
    has_semi_transparent_text = False

    for c in candidates:
        text = c.decoded_text.strip()
        if not text:
            c.classification = ClassificationType.INVISIBLE_LAYOUT_SPACER
            c.is_ocr_protected = True
            c.flag_reasons.append("empty_or_whitespace_spacer")
            continue

        sig = normalize_payload_signature(text)
        repeat_count = sig_counts.get(sig, 1)
        page_repeat = page_sig_counts.get((c.page, sig), 1)
        pages_appeared = len(sig_pages.get(sig, {c.page}))
        pstat = page_stats.get(c.page, PageContextStats(page=c.page))

        abs_rot = abs(c.rotation_deg)
        is_horizontal = abs_rot <= 2.0 or abs(abs_rot - 180.0) <= 2.0
        is_diag = is_diagonal_angle(c.rotation_deg, diagonal_angle_min, diagonal_angle_max)
        is_image_backed_ocr_page = pstat.has_large_image_xobject and pstat.visible_text_blocks <= 2

        is_zero_opacity = (
            c.fill_opacity_ca <= 0.02
            or c.text_render_mode_Tr == 3
            or c.has_transparent_smask
        )

        is_repeated_phrase = (
            page_repeat >= min_text_tiles_per_page
            or repeat_count >= 3
            or (page_count >= 2 and pages_appeared >= max(2, (page_count + 1) // 2))
        )

        # Protect horizontal 0° OCR text on scanned pages or non-repeating horizontal text
        if is_horizontal and (is_image_backed_ocr_page or not is_repeated_phrase):
            c.classification = ClassificationType.SEARCHABLE_OCR_LAYER
            c.is_ocr_protected = True
            c.flag_reasons.append("ocr_guard_horizontal_non_tiled")
            ocr_count += 1
            continue

        # For semi-transparent text (ca > 0.05), require geometric (diagonal) OR tiling repetition
        # so legitimate horizontal semi-transparent body/header text is not falsely flagged.
        if not is_zero_opacity and not is_diag and not is_repeated_phrase:
            c.classification = ClassificationType.INVISIBLE_LAYOUT_SPACER
            c.is_ocr_protected = True
            c.flag_reasons.append("non_tiled_horizontal_semi_transparent")
            continue

        c.is_ocr_protected = False
        if not is_zero_opacity:
            c.classification = ClassificationType.SEMI_TRANSPARENT_TEXT_WATERMARK
            has_semi_transparent_text = True
        else:
            c.classification = ClassificationType.RECIPIENT_TILED_TRACKING_WATERMARK

        if is_diag or not is_horizontal:
            c.flag_reasons.append(f"rotated_text_{c.rotation_deg:.1f}deg")
        if is_repeated_phrase:
            c.flag_reasons.append(f"repeated_payload_x{repeat_count}")
        if c.text_render_mode_Tr == 3:
            c.flag_reasons.append("render_mode_3_Tr")
        if c.fill_opacity_ca <= alpha_threshold:
            c.flag_reasons.append(f"fill_alpha_ca={c.fill_opacity_ca}")
        if c.stroke_opacity_CA <= alpha_threshold:
            c.flag_reasons.append(f"stroke_alpha_CA={c.stroke_opacity_CA}")
        if c.has_transparent_smask:
            c.flag_reasons.append("transparent_smask")

        watermark_count += 1

    img_count = len(image_candidates)
    overall_class = ClassificationType.NONE
    if watermark_count > 0 and img_count > 0:
        overall_class = ClassificationType.DUAL_LAYER_TEXT_AND_IMAGE_WATERMARK
    elif img_count > 0:
        overall_class = ClassificationType.TILED_IMAGE_WATERMARK
    elif watermark_count > 0:
        overall_class = (
            ClassificationType.SEMI_TRANSPARENT_TEXT_WATERMARK
            if has_semi_transparent_text
            else ClassificationType.RECIPIENT_TILED_TRACKING_WATERMARK
        )
    elif ocr_count > 0:
        overall_class = ClassificationType.SEARCHABLE_OCR_LAYER

    if ocr_count > 0 and (watermark_count > 0 or img_count > 0):
        ocr_risk = OcrRiskLevel.HIGH
    elif ocr_count > 0:
        ocr_risk = OcrRiskLevel.LOW
    else:
        ocr_risk = OcrRiskLevel.NONE

    return overall_class, ocr_risk


def matches_sanitize_rules(
    candidate: TextBlockCandidate,
    options: SanitizeOptions,
) -> bool:
    """Evaluate whether a flagged TextBlockCandidate should be excised under SanitizeOptions."""
    if not options.remove_text_watermarks:
        return False

    if candidate.classification == ClassificationType.INVISIBLE_LAYOUT_SPACER:
        return False

    if candidate.is_ocr_protected and not options.include_ocr_protected:
        # Allow explicit regex override even on protected text if user explicitly targets it
        if not (options.regex_pattern and re.search(options.regex_pattern, candidate.decoded_text)):
            return False

    if options.page_range is not None and candidate.page not in options.page_range:
        return False

    if not is_candidate_invisible(candidate, options.alpha_threshold):
        return False

    if options.min_rotation_deg is not None and abs(candidate.rotation_deg) < options.min_rotation_deg:
        return False

    if options.max_rotation_deg is not None and abs(candidate.rotation_deg) > options.max_rotation_deg:
        return False

    if options.exact_text is not None and candidate.decoded_text != options.exact_text:
        return False

    if options.regex_pattern is not None:
        if not re.search(options.regex_pattern, candidate.decoded_text):
            return False

    return True


def matches_image_sanitize_rules(
    candidate: ImageBlockCandidate,
    options: SanitizeOptions,
) -> bool:
    """Evaluate whether a flagged ImageBlockCandidate should be excised under SanitizeOptions."""
    if not options.remove_image_watermarks:
        return False

    if options.page_range is not None and candidate.page not in options.page_range:
        return False

    if candidate.fill_opacity_ca > options.max_image_alpha and not candidate.has_smask:
        return False

    if options.min_rotation_deg is not None and abs(candidate.rotation_deg) < options.min_rotation_deg:
        return False

    if options.max_rotation_deg is not None and abs(candidate.rotation_deg) > options.max_rotation_deg:
        return False

    return True
