import React from "react";
import type { SanitizeOptions } from "../types";

interface SanitizeControlsProps {
  options: SanitizeOptions;
  onChange: (next: SanitizeOptions) => void;
  pageRangeText: string;
  onPageRangeTextChange: (val: string) => void;
  isDigitallySigned: boolean;
  isSanitizing: boolean;
  onSanitize: () => void;
}

export const SanitizeControls: React.FC<SanitizeControlsProps> = ({
  options,
  onChange,
  pageRangeText,
  onPageRangeTextChange,
  isDigitallySigned,
  isSanitizing,
  onSanitize,
}) => {
  const update = <K extends keyof SanitizeOptions>(key: K, value: SanitizeOptions[K]) => {
    onChange({ ...options, [key]: value });
  };

  return (
    <div className="rounded-xl border border-amber-200/90 bg-white shadow-sm p-4 space-y-4">
      <div className="flex items-center justify-between border-b border-amber-100 pb-2.5">
        <h2 className="text-sm font-semibold text-slate-900">
          Selective Sanitization &amp; Verification Rules
        </h2>
        <span className="text-xs font-medium text-amber-800 bg-amber-50 border border-amber-200/80 px-2.5 py-0.5 rounded-full">
          150 DPI Gate: {options.verify_visual_gate ? options.verification_mode.toUpperCase() : "Bypassed"}
        </span>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-5 gap-3 text-xs">
        <div>
          <label className="block text-slate-600 font-medium mb-1">
            Text Alpha Max (τ = {options.alpha_threshold.toFixed(2)})
          </label>
          <input
            type="range"
            min={0}
            max={0.85}
            step={0.05}
            value={options.alpha_threshold}
            onChange={(e) => update("alpha_threshold", parseFloat(e.target.value))}
            className="w-full accent-amber-600"
          />
        </div>

        <div>
          <label className="block text-slate-600 font-medium mb-1">
            Image Alpha Max ({options.max_image_alpha.toFixed(2)})
          </label>
          <input
            type="range"
            min={0}
            max={1.0}
            step={0.05}
            value={options.max_image_alpha}
            onChange={(e) => update("max_image_alpha", parseFloat(e.target.value))}
            className="w-full accent-amber-600"
          />
        </div>

        <div>
          <label className="block text-slate-600 font-medium mb-1">Regex Filter (optional)</label>
          <input
            type="text"
            placeholder="e.g. Submitted to .* - Ref \d+"
            value={options.regex_pattern ?? ""}
            onChange={(e) => update("regex_pattern", e.target.value || null)}
            className="w-full rounded-lg border border-amber-200 bg-amber-50/30 px-2.5 py-1.5 text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
          />
        </div>

        <div>
          <label className="block text-slate-600 font-medium mb-1">Rotation Range |θ| (deg)</label>
          <div className="flex items-center gap-1.5">
            <input
              type="number"
              placeholder="Min"
              value={options.min_rotation_deg ?? ""}
              onChange={(e) =>
                update("min_rotation_deg", e.target.value ? parseFloat(e.target.value) : null)
              }
              className="w-1/2 rounded-lg border border-amber-200 bg-amber-50/30 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
            />
            <input
              type="number"
              placeholder="Max"
              value={options.max_rotation_deg ?? ""}
              onChange={(e) =>
                update("max_rotation_deg", e.target.value ? parseFloat(e.target.value) : null)
              }
              className="w-1/2 rounded-lg border border-amber-200 bg-amber-50/30 px-2 py-1.5 text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
            />
          </div>
        </div>

        <div>
          <label className="block text-slate-600 font-medium mb-1">Page Range (e.g. 1-3,5)</label>
          <input
            type="text"
            placeholder="All pages"
            value={pageRangeText}
            onChange={(e) => onPageRangeTextChange(e.target.value)}
            className="w-full rounded-lg border border-amber-200 bg-amber-50/30 px-2.5 py-1.5 text-slate-900 placeholder:text-slate-400 focus:border-amber-500 focus:outline-none"
          />
        </div>
      </div>

      <div className="grid grid-cols-2 md:grid-cols-4 lg:grid-cols-8 gap-2.5 text-xs">
        <label className="flex items-center gap-2 rounded-lg border border-amber-300 bg-amber-50/80 px-2.5 py-2 cursor-pointer text-amber-950 font-medium">
          <input
            type="checkbox"
            checked={options.remove_text_watermarks}
            onChange={(e) => update("remove_text_watermarks", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Layer A: Text</span>
        </label>

        <label className="flex items-center gap-2 rounded-lg border border-amber-300 bg-amber-50/80 px-2.5 py-2 cursor-pointer text-amber-950 font-medium">
          <input
            type="checkbox"
            checked={options.remove_image_watermarks}
            onChange={(e) => update("remove_image_watermarks", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Layer B: Images</span>
        </label>

        <label className="flex items-center gap-2 rounded-lg border border-amber-200/80 bg-white px-2.5 py-2 cursor-pointer text-slate-700 hover:bg-amber-50/40">
          <input
            type="checkbox"
            checked={options.strip_zero_opacity_annotations}
            onChange={(e) => update("strip_zero_opacity_annotations", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Strip Annots</span>
        </label>

        <label className="flex items-center gap-2 rounded-lg border border-amber-200/80 bg-white px-2.5 py-2 cursor-pointer text-slate-700 hover:bg-amber-50/40">
          <input
            type="checkbox"
            checked={options.strip_suspicious_ocgs}
            onChange={(e) => update("strip_suspicious_ocgs", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Strip OCGs</span>
        </label>

        <label className="flex items-center gap-2 rounded-lg border border-amber-200/80 bg-white px-2.5 py-2 cursor-pointer text-slate-700 hover:bg-amber-50/40">
          <input
            type="checkbox"
            checked={options.scrub_metadata}
            onChange={(e) => update("scrub_metadata", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Scrub Info / XMP</span>
        </label>

        <label className="flex items-center gap-2 rounded-lg border border-amber-200/80 bg-white px-2.5 py-2 cursor-pointer text-slate-700 hover:bg-amber-50/40">
          <input
            type="checkbox"
            checked={options.prune_orphan_resources}
            onChange={(e) => update("prune_orphan_resources", e.target.checked)}
            className="accent-amber-600"
          />
          <span>Prune Orphans</span>
        </label>

        <div className="flex items-center gap-1.5 rounded-lg border border-amber-200/80 bg-white px-2 py-1.5">
          <input
            type="checkbox"
            checked={options.verify_visual_gate}
            onChange={(e) => update("verify_visual_gate", e.target.checked)}
            className="accent-amber-600"
          />
          <select
            value={options.verification_mode}
            onChange={(e) =>
              update("verification_mode", e.target.value as "auto" | "strict" | "masked")
            }
            className="bg-transparent text-xs text-slate-800 focus:outline-none w-full"
          >
            <option value="auto" className="bg-white">Gate: Auto</option>
            <option value="masked" className="bg-white">Gate: Masked</option>
            <option value="strict" className="bg-white">Gate: Strict</option>
          </select>
        </div>

        <label className="flex items-center gap-2 rounded-lg border border-rose-200 bg-rose-50/70 px-2.5 py-2 cursor-pointer text-rose-900">
          <input
            type="checkbox"
            checked={options.include_ocr_protected}
            onChange={(e) => update("include_ocr_protected", e.target.checked)}
            className="accent-rose-600"
          />
          <span>Override OCR</span>
        </label>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-amber-100">
        <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
          <input
            type="checkbox"
            checked={options.policy_acknowledged}
            onChange={(e) => update("policy_acknowledged", e.target.checked)}
            className="accent-amber-600"
          />
          <span>
            Governance Policy: I confirm I am authorized to inspect and sanitize this document.
          </span>
        </label>

        <button
          type="button"
          disabled={!options.policy_acknowledged || isSanitizing}
          onClick={onSanitize}
          className={`px-4 py-2 rounded-lg text-xs font-semibold transition shadow-sm ${
            !options.policy_acknowledged || isSanitizing
              ? "bg-slate-200 text-slate-400 cursor-not-allowed shadow-none"
              : isDigitallySigned
                ? "bg-amber-600 hover:bg-amber-500 text-white"
                : "bg-gradient-to-r from-amber-600 to-yellow-600 hover:from-amber-500 hover:to-yellow-500 text-white"
          }`}
        >
          {isSanitizing
            ? "Sanitizing & Verifying..."
            : isDigitallySigned
              ? "Sanitize Signed PDF..."
              : "Lossless Sanitize & Verify"}
        </button>
      </div>
    </div>
  );
};
