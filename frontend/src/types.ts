export type ClassificationType =
  | "RECIPIENT_TILED_TRACKING_WATERMARK"
  | "SEMI_TRANSPARENT_TEXT_WATERMARK"
  | "TILED_IMAGE_WATERMARK"
  | "DUAL_LAYER_TEXT_AND_IMAGE_WATERMARK"
  | "INVISIBLE_WATERMARK"
  | "SEARCHABLE_OCR_LAYER"
  | "INVISIBLE_LAYOUT_SPACER"
  | "NONE";

export type OcrRiskLevel = "NONE" | "LOW" | "HIGH";

export interface DetailedOccurrence {
  page: number;
  ext_gstate_id: string | null;
  fill_opacity_ca: number;
  stroke_opacity_CA: number;
  text_render_mode_Tr: number;
  font_id: string | null;
  font_size_pt: number;
  color_hex: string;
  rotation_deg: number;
  instances_on_page: number;
  decoded_text: string;
  classification: ClassificationType;
  source_type: "page" | "form_xobject";
  xobject_name: string | null;
  is_ocr_protected: boolean;
  has_transparent_smask: boolean;
}

export interface MetadataFinding {
  source: "info" | "xmp";
  key: string;
  value: string;
  suspicious: boolean;
  reason: string | null;
}

export interface OcgFinding {
  name: string;
  object_ref: string;
  default_state: string | null;
  print_state: string | null;
  view_state: string | null;
  suspicious: boolean;
  reason: string | null;
}

export interface AnnotationFinding {
  page: number;
  subtype: string;
  contents: string;
  opacity_CA: number | null;
  rect: number[];
  suspicious: boolean;
  reason: string | null;
}

export interface AuxiliaryFindings {
  metadata: MetadataFinding[];
  ocgs: OcgFinding[];
  annotations: AnnotationFinding[];
}

export interface ImageOccurrence {
  page: number;
  xobject_name: string;
  ext_gstate_id: string | null;
  fill_opacity_ca: number;
  has_smask: boolean;
  width: number;
  height: number;
  rotation_deg: number;
  instances_on_page: number;
  source_type: "page" | "form_xobject";
  parent_xobject_name: string | null;
  classification: ClassificationType;
}

export interface FindingsSummary {
  zero_opacity_watermarks_count: number;
  image_watermarks_count: number;
  ocr_protected_blocks_count: number;
  unique_payloads: string[];
  unique_image_xobjects: string[];
  classification: ClassificationType;
  ocr_layer_risk: OcrRiskLevel;
}

export interface InspectionReport {
  document_name: string;
  page_count: number;
  pdf_version: string;
  is_encrypted: boolean;
  is_digitally_signed: boolean;
  signature_fields: string[];
  has_incremental_updates: boolean;
  findings_summary: FindingsSummary;
  detailed_occurrences: DetailedOccurrence[];
  image_occurrences: ImageOccurrence[];
  auxiliary_findings: AuxiliaryFindings;
}

export interface SanitizeOptions {
  alpha_threshold: number;
  max_image_alpha: number;
  min_text_tiles_per_page: number;
  min_image_tiles_per_page: number;
  diagonal_angle_min: number;
  diagonal_angle_max: number;
  remove_text_watermarks: boolean;
  remove_image_watermarks: boolean;
  exact_text: string | null;
  regex_pattern: string | null;
  min_rotation_deg: number | null;
  max_rotation_deg: number | null;
  page_range: number[] | null;
  include_ocr_protected: boolean;
  strip_zero_opacity_annotations: boolean;
  strip_suspicious_ocgs: boolean;
  scrub_metadata: boolean;
  prune_orphan_resources: boolean;
  verify_visual_gate: boolean;
  verification_mode: "auto" | "strict" | "masked";
  verify_dpi: number;
  allow_visual_diff: boolean;
  confirm_invalidate_signature: boolean;
  policy_acknowledged: boolean;
  password: string | null;
}

export interface PageVerificationResult {
  page: number;
  mse: number;
  global_mse: number;
  ssim: number;
  safe_zone_coverage_pct: number;
  passed: boolean;
}

export interface VerificationResult {
  executed: boolean;
  mode: "strict" | "masked";
  dpi: number;
  all_passed: boolean;
  max_mse: number;
  max_global_mse: number;
  min_ssim: number;
  page_results: PageVerificationResult[];
  error_message: string | null;
}

export interface SanitizeReport {
  document_name: string;
  sanitized: boolean;
  removed_text_blocks: number;
  removed_image_invocations: number;
  removed_image_xobjects: string[];
  removed_form_xobject_invocations: number;
  sanitized_form_xobjects: number;
  removed_annotations: number;
  removed_ocgs: number;
  scrubbed_metadata_keys: string[];
  pruned_ext_gstates: number;
  pruned_fonts: number;
  pruned_xobjects: number;
  modified_pages: number[];
  verification: VerificationResult;
  warnings: string[];
}

export interface SessionCreateResponse {
  session_id: string;
  inspection: InspectionReport;
}

export interface SessionSanitizeResponse {
  session_id: string;
  sanitized_ready: boolean;
  report: SanitizeReport;
}
