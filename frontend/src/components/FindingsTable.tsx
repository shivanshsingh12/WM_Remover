import React, { useState } from "react";
import type { InspectionReport } from "../types";

interface FindingsTableProps {
  report: InspectionReport;
  onExportReport: (format: "json" | "markdown" | "csv") => void;
}

export const FindingsTable: React.FC<FindingsTableProps> = ({
  report,
  onExportReport,
}) => {
  const [tab, setTab] = useState<"occurrences" | "images" | "metadata" | "ocgs" | "annots">(
    "occurrences"
  );

  const aux = report.auxiliary_findings;

  return (
    <div className="rounded-xl border border-amber-200/90 bg-white shadow-sm overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3 border-b border-amber-100 bg-gradient-to-r from-amber-50/70 to-white">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setTab("occurrences")}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              tab === "occurrences"
                ? "bg-amber-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200/70"
            }`}
          >
            Layer A: Text ({report.detailed_occurrences.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("images")}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              tab === "images"
                ? "bg-amber-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200/70"
            }`}
          >
            Layer B: Images ({report.image_occurrences?.length ?? 0})
          </button>
          <button
            type="button"
            onClick={() => setTab("metadata")}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              tab === "metadata"
                ? "bg-amber-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200/70"
            }`}
          >
            Info / XMP ({aux.metadata.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("ocgs")}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              tab === "ocgs"
                ? "bg-amber-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200/70"
            }`}
          >
            OCG Layers ({aux.ocgs.length})
          </button>
          <button
            type="button"
            onClick={() => setTab("annots")}
            className={`px-3 py-1.5 text-xs font-medium rounded-lg transition ${
              tab === "annots"
                ? "bg-amber-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200/70"
            }`}
          >
            Annotations ({aux.annotations.length})
          </button>
        </div>

        <div className="flex items-center gap-2">
          <span className="text-xs text-slate-600">Export Audit:</span>
          {(["json", "markdown", "csv"] as const).map((fmt) => (
            <button
              key={fmt}
              type="button"
              onClick={() => onExportReport(fmt)}
              className="px-2.5 py-1 text-xs rounded border border-amber-300 bg-amber-50 text-amber-900 hover:bg-amber-100 uppercase font-medium"
            >
              {fmt}
            </button>
          ))}
        </div>
      </div>

      <div className="overflow-x-auto max-h-80">
        {tab === "occurrences" && (
          <table className="w-full text-left text-xs">
            <thead className="bg-amber-50/90 text-amber-900 uppercase sticky top-0 border-b border-amber-100">
              <tr>
                <th className="px-3 py-2">Page</th>
                <th className="px-3 py-2">ExtGState</th>
                <th className="px-3 py-2">ca / CA</th>
                <th className="px-3 py-2">Tr</th>
                <th className="px-3 py-2">Font</th>
                <th className="px-3 py-2">Color</th>
                <th className="px-3 py-2">Rot</th>
                <th className="px-3 py-2">Count</th>
                <th className="px-3 py-2">Source</th>
                <th className="px-3 py-2">Class</th>
                <th className="px-3 py-2">Decoded Text</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-amber-100/70">
              {report.detailed_occurrences.length === 0 ? (
                <tr>
                  <td colSpan={11} className="px-4 py-6 text-center text-slate-500">
                    No zero-opacity or invisible text occurrences found.
                  </td>
                </tr>
              ) : (
                report.detailed_occurrences.map((occ, idx) => (
                  <tr key={idx} className="hover:bg-amber-50/40">
                    <td className="px-3 py-2 font-mono text-slate-800">{occ.page}</td>
                    <td className="px-3 py-2 font-mono text-slate-600">
                      {occ.ext_gstate_id || "-"}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">
                      {occ.fill_opacity_ca} / {occ.stroke_opacity_CA}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">{occ.text_render_mode_Tr}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">
                      {occ.font_id || "-"} ({occ.font_size_pt}pt)
                    </td>
                    <td className="px-3 py-2 text-slate-800">
                      <span className="inline-flex items-center gap-1.5 font-mono">
                        <span
                          className="w-3 h-3 rounded border border-slate-300 inline-block"
                          style={{ backgroundColor: occ.color_hex }}
                        />
                        {occ.color_hex}
                      </span>
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">{occ.rotation_deg}°</td>
                    <td className="px-3 py-2 font-mono font-semibold text-slate-900">
                      {occ.instances_on_page}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-600">
                      {occ.source_type === "form_xobject"
                        ? `XObj ${occ.xobject_name || ""}`
                        : "page"}
                    </td>
                    <td className="px-3 py-2">
                      <span
                        className={`px-2 py-0.5 rounded-full text-[11px] font-medium ${
                          occ.is_ocr_protected
                            ? "bg-sky-50 text-sky-700 border border-sky-200"
                            : "bg-rose-50 text-rose-700 border border-rose-200"
                        }`}
                      >
                        {occ.is_ocr_protected ? "OCR Protected" : "Watermark"}
                      </span>
                    </td>
                    <td className="px-3 py-2 max-w-xs truncate font-mono text-slate-800" title={occ.decoded_text}>
                      {occ.decoded_text}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {tab === "images" && (
          <table className="w-full text-left text-xs">
            <thead className="bg-amber-50/90 text-amber-900 uppercase sticky top-0 border-b border-amber-100">
              <tr>
                <th className="px-3 py-2">Page</th>
                <th className="px-3 py-2">XObject</th>
                <th className="px-3 py-2">Dimensions</th>
                <th className="px-3 py-2">/SMask</th>
                <th className="px-3 py-2">ExtGState</th>
                <th className="px-3 py-2">ca</th>
                <th className="px-3 py-2">Rot</th>
                <th className="px-3 py-2">Tiles/Page</th>
                <th className="px-3 py-2">Source</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-amber-100/70">
              {(report.image_occurrences?.length ?? 0) === 0 ? (
                <tr>
                  <td colSpan={9} className="px-4 py-6 text-center text-slate-500">
                    No tiled or semi-transparent Image XObject watermarks found.
                  </td>
                </tr>
              ) : (
                report.image_occurrences.map((img, idx) => (
                  <tr key={idx} className="hover:bg-amber-50/40">
                    <td className="px-3 py-2 font-mono text-slate-800">{img.page}</td>
                    <td className="px-3 py-2 font-mono text-rose-700 font-medium">{img.xobject_name}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">
                      {img.width} × {img.height}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">
                      {img.has_smask ? "Yes" : "No"}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-600">
                      {img.ext_gstate_id || "-"}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">{img.fill_opacity_ca}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">{img.rotation_deg}°</td>
                    <td className="px-3 py-2 font-mono font-semibold text-slate-900">
                      {img.instances_on_page}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-600">
                      {img.source_type === "form_xobject"
                        ? `Form ${img.parent_xobject_name || ""}`
                        : "page"}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {tab === "metadata" && (
          <table className="w-full text-left text-xs">
            <thead className="bg-amber-50/90 text-amber-900 uppercase border-b border-amber-100">
              <tr>
                <th className="px-3 py-2">Source</th>
                <th className="px-3 py-2">Key</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Value</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-amber-100/70">
              {aux.metadata.length === 0 ? (
                <tr>
                  <td colSpan={4} className="px-4 py-6 text-center text-slate-500">
                    No Info or XMP metadata entries found.
                  </td>
                </tr>
              ) : (
                aux.metadata.map((m, idx) => (
                  <tr key={idx} className="hover:bg-amber-50/40">
                    <td className="px-3 py-2 uppercase font-mono text-slate-800">{m.source}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">{m.key}</td>
                    <td className="px-3 py-2">
                      {m.suspicious ? (
                        <span className="text-amber-700 font-medium">Flagged ({m.reason})</span>
                      ) : (
                        <span className="text-slate-500">Normal</span>
                      )}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800 max-w-md truncate">
                      {m.value}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {tab === "ocgs" && (
          <table className="w-full text-left text-xs">
            <thead className="bg-amber-50/90 text-amber-900 uppercase border-b border-amber-100">
              <tr>
                <th className="px-3 py-2">Name</th>
                <th className="px-3 py-2">Ref</th>
                <th className="px-3 py-2">Default</th>
                <th className="px-3 py-2">View / Print</th>
                <th className="px-3 py-2">Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-amber-100/70">
              {aux.ocgs.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                    No Optional Content Groups (/OCGs) found.
                  </td>
                </tr>
              ) : (
                aux.ocgs.map((o, idx) => (
                  <tr key={idx} className="hover:bg-amber-50/40">
                    <td className="px-3 py-2 font-medium text-slate-900">{o.name}</td>
                    <td className="px-3 py-2 font-mono text-slate-700">{o.object_ref}</td>
                    <td className="px-3 py-2 font-mono text-slate-700">{o.default_state || "-"}</td>
                    <td className="px-3 py-2 font-mono text-slate-700">
                      {o.view_state || "-"} / {o.print_state || "-"}
                    </td>
                    <td className="px-3 py-2">
                      {o.suspicious ? (
                        <span className="text-rose-700 font-medium">{o.reason}</span>
                      ) : (
                        <span className="text-slate-500">Normal</span>
                      )}
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}

        {tab === "annots" && (
          <table className="w-full text-left text-xs">
            <thead className="bg-amber-50/90 text-amber-900 uppercase border-b border-amber-100">
              <tr>
                <th className="px-3 py-2">Page</th>
                <th className="px-3 py-2">Subtype</th>
                <th className="px-3 py-2">/CA</th>
                <th className="px-3 py-2">Status</th>
                <th className="px-3 py-2">Contents</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-amber-100/70">
              {aux.annotations.length === 0 ? (
                <tr>
                  <td colSpan={5} className="px-4 py-6 text-center text-slate-500">
                    No Watermark / Stamp / FreeText annotations found.
                  </td>
                </tr>
              ) : (
                aux.annotations.map((a, idx) => (
                  <tr key={idx} className="hover:bg-amber-50/40">
                    <td className="px-3 py-2 font-mono text-slate-800">{a.page}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">{a.subtype}</td>
                    <td className="px-3 py-2 font-mono text-slate-800">{a.opacity_CA ?? "-"}</td>
                    <td className="px-3 py-2">
                      {a.suspicious ? (
                        <span className="text-rose-700 font-medium">{a.reason}</span>
                      ) : (
                        <span className="text-slate-500">Normal</span>
                      )}
                    </td>
                    <td className="px-3 py-2 font-mono text-slate-800">{a.contents || "-"}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
};
