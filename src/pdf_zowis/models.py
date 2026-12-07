"""Pydantic v2 data models for PDF-ZOWIS inspection, X-Ray, and sanitization."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class ClassificationType(str, Enum):
    RECIPIENT_TILED_TRACKING_WATERMARK = "RECIPIENT_TILED_TRACKING_WATERMARK"
    SEMI_TRANSPARENT_TEXT_WATERMARK = "SEMI_TRANSPARENT_TEXT_WATERMARK"
    TILED_IMAGE_WATERMARK = "TILED_IMAGE_WATERMARK"
    DUAL_LAYER_TEXT_AND_IMAGE_WATERMARK = "DUAL_LAYER_TEXT_AND_IMAGE_WATERMARK"
    INVISIBLE_WATERMARK = "INVISIBLE_WATERMARK"
    SEARCHABLE_OCR_LAYER = "SEARCHABLE_OCR_LAYER"
    INVISIBLE_LAYOUT_SPACER = "INVISIBLE_LAYOUT_SPACER"
    NONE = "NONE"


class OcrRiskLevel(str, Enum):
    NONE = "NONE"
    LOW = "LOW"
    HIGH = "HIGH"


class PreFlightInfo(BaseModel):
    pdf_version: str
    page_count: int
    is_encrypted: bool = False
    requires_password: bool = False
    encryption_permissions_restricted: bool = False
    is_digitally_signed: bool = False
    signature_fields: list[str] = Field(default_factory=list)
    has_perms_lock: bool = False
    has_incremental_updates: bool = False
    eof_count: int = 1
    is_linearized: bool = False


class TextBlockCandidate(BaseModel):
    page: int
    block_index: int
    source_type: Literal["page", "form_xobject"] = "page"
    xobject_name: str | None = None
    ext_gstate_id: str | None = None
    fill_opacity_ca: float = 1.0
    stroke_opacity_CA: float = 1.0
    has_transparent_smask: bool = False
    text_render_mode_Tr: int = 0
    font_id: str | None = None
    font_size_pt: float = 0.0
    color_space: str | None = None
    color_hex: str = "#000000"
    rotation_deg: float = 0.0
    effective_scale: float = 0.0
    tx: float = 0.0
    ty: float = 0.0
    decoded_text: str = ""
    classification: ClassificationType = ClassificationType.INVISIBLE_WATERMARK
    is_ocr_protected: bool = False
    flag_reasons: list[str] = Field(default_factory=list)


class ImageBlockCandidate(BaseModel):
    page: int
    op_index: int
    source_type: Literal["page", "form_xobject"] = "page"
    parent_xobject_name: str | None = None
    xobject_name: str
    ext_gstate_id: str | None = None
    fill_opacity_ca: float = 1.0
    has_smask: bool = False
    width: int = 0
    height: int = 0
    rotation_deg: float = 0.0
    instances_on_page: int = 1
    flag_reasons: list[str] = Field(default_factory=list)


class ImageOccurrence(BaseModel):
    page: int
    xobject_name: str
    ext_gstate_id: str | None = None
    fill_opacity_ca: float
    has_smask: bool
    width: int
    height: int
    rotation_deg: float
    instances_on_page: int
    source_type: Literal["page", "form_xobject"] = "page"
    parent_xobject_name: str | None = None
    classification: ClassificationType = ClassificationType.TILED_IMAGE_WATERMARK


class DetailedOccurrence(BaseModel):
    page: int
    ext_gstate_id: str | None = None
    fill_opacity_ca: float
    stroke_opacity_CA: float
    text_render_mode_Tr: int
    font_id: str | None = None
    font_size_pt: float
    color_hex: str
    rotation_deg: float
    instances_on_page: int
    decoded_text: str
    classification: ClassificationType = ClassificationType.RECIPIENT_TILED_TRACKING_WATERMARK
    source_type: Literal["page", "form_xobject"] = "page"
    xobject_name: str | None = None
    is_ocr_protected: bool = False
    has_transparent_smask: bool = False


class MetadataFinding(BaseModel):
    source: Literal["info", "xmp"]
    key: str
    value: str
    suspicious: bool = False
    reason: str | None = None


class OcgFinding(BaseModel):
    name: str
    object_ref: str
    default_state: str | None = None
    print_state: str | None = None
    view_state: str | None = None
    suspicious: bool = False
    reason: str | None = None


class AnnotationFinding(BaseModel):
    page: int
    subtype: str
    contents: str = ""
    opacity_CA: float | None = None
    rect: list[float] = Field(default_factory=list)
    suspicious: bool = False
    reason: str | None = None


class AuxiliaryFindings(BaseModel):
    metadata: list[MetadataFinding] = Field(default_factory=list)
    ocgs: list[OcgFinding] = Field(default_factory=list)
    annotations: list[AnnotationFinding] = Field(default_factory=list)


class FindingsSummary(BaseModel):
    zero_opacity_watermarks_count: int
    image_watermarks_count: int = 0
    ocr_protected_blocks_count: int = 0
    unique_payloads: list[str] = Field(default_factory=list)
    unique_image_xobjects: list[str] = Field(default_factory=list)
    classification: ClassificationType = ClassificationType.NONE
    ocr_layer_risk: OcrRiskLevel = OcrRiskLevel.NONE


class InspectionReport(BaseModel):
    document_name: str
    page_count: int
    pdf_version: str = "1.4"
    is_encrypted: bool = False
    is_digitally_signed: bool = False
    signature_fields: list[str] = Field(default_factory=list)
    has_incremental_updates: bool = False
    findings_summary: FindingsSummary
    detailed_occurrences: list[DetailedOccurrence] = Field(default_factory=list)
    image_occurrences: list[ImageOccurrence] = Field(default_factory=list)
    auxiliary_findings: AuxiliaryFindings = Field(default_factory=AuxiliaryFindings)
    candidates: list[TextBlockCandidate] = Field(default_factory=list, exclude=True)
    image_candidates: list[ImageBlockCandidate] = Field(default_factory=list, exclude=True)


class SanitizeOptions(BaseModel):
    alpha_threshold: float = Field(default=0.65, ge=0.0, le=1.0)
    max_image_alpha: float = Field(default=0.85, ge=0.0, le=1.0)
    min_text_tiles_per_page: int = Field(default=2, ge=1)
    min_image_tiles_per_page: int = Field(default=2, ge=1)
    diagonal_angle_min: float = Field(default=15.0, ge=0.0, le=90.0)
    diagonal_angle_max: float = Field(default=75.0, ge=0.0, le=90.0)
    remove_text_watermarks: bool = True
    remove_image_watermarks: bool = True
    exact_text: str | None = None
    regex_pattern: str | None = None
    min_rotation_deg: float | None = None
    max_rotation_deg: float | None = None
    page_range: list[int] | None = None  # 1-based inclusive page numbers; None = all
    include_ocr_protected: bool = False
    strip_zero_opacity_annotations: bool = True
    strip_suspicious_ocgs: bool = True
    scrub_metadata: bool = False
    scrub_metadata_keys: list[str] | None = None
    prune_orphan_resources: bool = True
    cleanup_residual_states: bool = True
    verify_visual_gate: bool = True
    verification_mode: Literal["auto", "strict", "masked"] = "auto"
    verify_dpi: int = Field(default=150, ge=72, le=300)
    allow_visual_diff: bool = False
    confirm_invalidate_signature: bool = False
    policy_acknowledged: bool = False
    password: str | None = None


class PageVerificationResult(BaseModel):
    page: int
    mse: float
    global_mse: float = 0.0
    ssim: float
    safe_zone_coverage_pct: float = 100.0
    passed: bool


class VerificationResult(BaseModel):
    executed: bool = False
    mode: Literal["strict", "masked"] = "strict"
    dpi: int = 150
    all_passed: bool = True
    max_mse: float = 0.0
    max_global_mse: float = 0.0
    min_ssim: float = 1.0
    page_results: list[PageVerificationResult] = Field(default_factory=list)
    error_message: str | None = None


class ResidualCleanupReport(BaseModel):
    pages_processed: int = 0
    collapsed_empty_qQ_scopes: int = 0
    collapsed_empty_BT_blocks: int = 0
    pruned_dead_state_ops: int = 0
    purged_extgstates: list[str] = Field(default_factory=list)
    purged_fonts: list[str] = Field(default_factory=list)
    purged_xobjects: list[str] = Field(default_factory=list)


class SanitizeReport(BaseModel):
    document_name: str
    sanitized: bool
    removed_text_blocks: int = 0
    removed_image_invocations: int = 0
    removed_image_xobjects: list[str] = Field(default_factory=list)
    removed_form_xobject_invocations: int = 0
    sanitized_form_xobjects: int = 0
    removed_annotations: int = 0
    removed_ocgs: int = 0
    scrubbed_metadata_keys: list[str] = Field(default_factory=list)
    pruned_ext_gstates: int = 0
    pruned_fonts: int = 0
    pruned_xobjects: int = 0
    residual_cleanup: ResidualCleanupReport = Field(default_factory=ResidualCleanupReport)
    modified_pages: list[int] = Field(default_factory=list)
    verification: VerificationResult = Field(default_factory=VerificationResult)
    warnings: list[str] = Field(default_factory=list)
    report_before: InspectionReport | None = None
    report_after: InspectionReport | None = None
