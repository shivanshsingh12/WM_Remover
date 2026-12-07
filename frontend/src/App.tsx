import React, { useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Download,
  FileCheck2,
  Files,
  Lock,
  Plus,
  ShieldAlert,
  Trash2,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import {
  ApiError,
  createSession,
  fetchReportExport,
  fetchSessionPdfBytes,
  runBatchSanitize,
  runSanitizeSession,
  wipeSession,
} from "./api";
import { FindingsTable } from "./components/FindingsTable";
import { PdfPane } from "./components/PdfPane";
import { SanitizeControls } from "./components/SanitizeControls";
import type { InspectionReport, SanitizeOptions, SanitizeReport } from "./types";

function parsePageRangeInput(raw: string): number[] | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const pages = new Set<number>();
  for (const part of trimmed.split(",")) {
    const p = part.trim();
    if (!p) continue;
    if (p.includes("-")) {
      const [a, b] = p.split("-", 2).map((n) => parseInt(n.trim(), 10));
      if (!Number.isNaN(a) && !Number.isNaN(b)) {
        for (let k = Math.min(a, b); k <= Math.max(a, b); k++) {
          if (k >= 1) pages.add(k);
        }
      }
    } else {
      const num = parseInt(p, 10);
      if (!Number.isNaN(num) && num >= 1) pages.add(num);
    }
  }
  return pages.size > 0 ? Array.from(pages).sort((a, b) => a - b) : null;
}

const DEFAULT_OPTIONS: SanitizeOptions = {
  alpha_threshold: 0.65,
  max_image_alpha: 0.85,
  min_text_tiles_per_page: 2,
  min_image_tiles_per_page: 2,
  diagonal_angle_min: 15.0,
  diagonal_angle_max: 75.0,
  remove_text_watermarks: true,
  remove_image_watermarks: true,
  exact_text: null,
  regex_pattern: null,
  min_rotation_deg: null,
  max_rotation_deg: null,
  page_range: null,
  include_ocr_protected: false,
  strip_zero_opacity_annotations: true,
  strip_suspicious_ocgs: true,
  scrub_metadata: false,
  prune_orphan_resources: true,
  verify_visual_gate: true,
  verification_mode: "auto",
  verify_dpi: 150,
  allow_visual_diff: false,
  confirm_invalidate_signature: false,
  policy_acknowledged: false,
  password: null,
};

interface QueuedDoc {
  id: string;
  file: File;
  sessionId: string;
  report: InspectionReport;
  originalBytes: Uint8Array;
  xrayBytes: Uint8Array;
  sanitizedBytes: Uint8Array | null;
  sanitizeReport: SanitizeReport | null;
}

export default function App() {
  const [mode, setMode] = useState<"single" | "batch">("single");
  const [queue, setQueue] = useState<QueuedDoc[]>([]);
  const [activeDocId, setActiveDocId] = useState<string | null>(null);

  const activeDoc = queue.find((d) => d.id === activeDocId) ?? queue[0] ?? null;
  const sessionId = activeDoc?.sessionId ?? null;
  const report = activeDoc?.report ?? null;
  const originalBytes = activeDoc?.originalBytes ?? null;
  const xrayBytes = activeDoc?.xrayBytes ?? null;
  const sanitizedBytes = activeDoc?.sanitizedBytes ?? null;
  const sanitizeReport = activeDoc?.sanitizeReport ?? null;

  const [leftView, setLeftView] = useState<"original" | "sanitized">("original");
  const [pageNumber, setPageNumber] = useState(1);
  const [numPages, setNumPages] = useState(1);
  const [scale, setScale] = useState(1.1);

  const [options, setOptions] = useState<SanitizeOptions>(DEFAULT_OPTIONS);
  const [pageRangeText, setPageRangeText] = useState("");
  const [passwordPromptFile, setPasswordPromptFile] = useState<File | null>(null);
  const [passwordInput, setPasswordInput] = useState("");
  const [showSignedModal, setShowSignedModal] = useState(false);

  const [loading, setLoading] = useState(false);
  const [sanitizing, setSanitizing] = useState(false);
  const [errorBanner, setErrorBanner] = useState<string | null>(null);

  // Batch state
  const [batchFiles, setBatchFiles] = useState<File[]>([]);
  const [batchProcessing, setBatchProcessing] = useState(false);

  const handleUploadFiles = async (files: File[], password?: string) => {
    if (files.length === 0) return;
    setErrorBanner(null);
    setLoading(true);
    let firstAddedId: string | null = null;
    try {
      for (const file of files) {
        try {
          const created = await createSession(
            file,
            options.alpha_threshold,
            options.max_image_alpha,
            password
          );
          const [orig, xray] = await Promise.all([
            fetchSessionPdfBytes(created.session_id, "original"),
            fetchSessionPdfBytes(created.session_id, "xray", {
              alpha: options.alpha_threshold,
              maxImageAlpha: options.max_image_alpha,
              includeOcr: options.include_ocr_protected,
            }),
          ]);
          const docId = `${created.session_id}-${Date.now()}`;
          const newDoc: QueuedDoc = {
            id: docId,
            file,
            sessionId: created.session_id,
            report: created.inspection,
            originalBytes: orig,
            xrayBytes: xray,
            sanitizedBytes: null,
            sanitizeReport: null,
          };
          setQueue((prev) => [...prev, newDoc]);
          if (!firstAddedId) {
            firstAddedId = docId;
            setActiveDocId(docId);
            setLeftView("original");
            setPageNumber(1);
            setNumPages(created.inspection.page_count);
          }
          setPasswordPromptFile(null);
          setPasswordInput("");
        } catch (err) {
          if (err instanceof ApiError && err.code === "PASSWORD_REQUIRED") {
            setPasswordPromptFile(file);
            setErrorBanner(
              `Password required for "${file.name}". Enter its decryption password to inspect.`
            );
          } else {
            setErrorBanner(
              err instanceof Error ? `${file.name}: ${err.message}` : `Failed to upload ${file.name}`
            );
          }
        }
      }
    } finally {
      setLoading(false);
    }
  };

  const handleSelectDoc = (doc: QueuedDoc) => {
    setActiveDocId(doc.id);
    setLeftView(doc.sanitizedBytes ? "sanitized" : "original");
    setPageNumber(1);
    setNumPages(doc.report.page_count);
    setErrorBanner(null);
  };

  const handleRemoveDoc = async (doc: QueuedDoc, e: React.MouseEvent) => {
    e.stopPropagation();
    await wipeSession(doc.sessionId).catch(() => {});
    setQueue((prev) => {
      const next = prev.filter((item) => item.id !== doc.id);
      if (activeDocId === doc.id) {
        const fallback = next[0] ?? null;
        setActiveDocId(fallback?.id ?? null);
        if (fallback) {
          setLeftView(fallback.sanitizedBytes ? "sanitized" : "original");
          setPageNumber(1);
          setNumPages(fallback.report.page_count);
        }
      }
      return next;
    });
  };

  const executeSanitize = async (confirmSig = false) => {
    if (!activeDoc) return;
    setErrorBanner(null);
    setSanitizing(true);
    try {
      const payload: SanitizeOptions = {
        ...options,
        page_range: parsePageRangeInput(pageRangeText),
        confirm_invalidate_signature: confirmSig,
      };
      const res = await runSanitizeSession(activeDoc.sessionId, payload);
      const cleanBytes = await fetchSessionPdfBytes(activeDoc.sessionId, "sanitized", {
        wipeAfterDownload: false,
      });
      setQueue((prev) =>
        prev.map((d) =>
          d.id === activeDoc.id
            ? { ...d, sanitizeReport: res.report, sanitizedBytes: cleanBytes }
            : d
        )
      );
      setLeftView("sanitized");
      setShowSignedModal(false);
    } catch (err) {
      if (err instanceof ApiError && err.code === "SIGNED_PDF_BLOCKED") {
        setShowSignedModal(true);
      } else {
        setErrorBanner(err instanceof Error ? err.message : "Sanitization failed");
      }
    } finally {
      setSanitizing(false);
    }
  };

  const handleSanitizeQueueZip = async () => {
    if (queue.length === 0) return;
    setErrorBanner(null);
    setBatchProcessing(true);
    try {
      const zipBlob = await runBatchSanitize(
        queue.map((d) => d.file),
        {
          ...options,
          page_range: parsePageRangeInput(pageRangeText),
        }
      );
      const url = URL.createObjectURL(zipBlob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "pdf_zowis_sanitized_batch.zip";
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Batch sanitization failed");
    } finally {
      setBatchProcessing(false);
    }
  };

  const handleDownloadSanitized = () => {
    if (!sanitizedBytes || !report) return;
    const blob = new Blob([new Uint8Array(sanitizedBytes)], { type: "application/pdf" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = report.document_name.replace(/\.pdf$/i, "") + "_sanitized.pdf";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleDownloadXray = () => {
    if (!xrayBytes || !report) return;
    const blob = new Blob([new Uint8Array(xrayBytes)], { type: "application/pdf" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = report.document_name.replace(/\.pdf$/i, "") + "_xray.pdf";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleExportReport = async (format: "json" | "markdown" | "csv") => {
    if (!sessionId || !report) return;
    const text = await fetchReportExport(sessionId, format, options.alpha_threshold);
    const ext = format === "markdown" ? "md" : format;
    const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = report.document_name.replace(/\.pdf$/i, "") + `_audit.${ext}`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleWipeSession = async () => {
    await Promise.all(queue.map((d) => wipeSession(d.sessionId).catch(() => {})));
    setQueue([]);
    setActiveDocId(null);
    setErrorBanner(null);
  };

  const handleBatchSubmit = async () => {
    if (batchFiles.length === 0) return;
    setErrorBanner(null);
    setBatchProcessing(true);
    try {
      const zipBlob = await runBatchSanitize(batchFiles, {
        ...options,
        page_range: parsePageRangeInput(pageRangeText),
      });
      const url = URL.createObjectURL(zipBlob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "pdf_zowis_sanitized_batch.zip";
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Batch sanitization failed");
    } finally {
      setBatchProcessing(false);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-b from-amber-50/40 via-white to-amber-50/30 text-slate-900 flex flex-col">
      {/* Top Bar */}
      <header className="border-b border-amber-200/80 bg-white/95 backdrop-blur px-6 py-3 flex flex-wrap items-center justify-between gap-4 shadow-sm">
        <div className="flex items-center gap-3.5">
          <img
            src="/birkin-logo.png"
            alt="Birkin Capital"
            className="h-12 w-auto object-contain"
          />
          <div className="border-l border-amber-200 pl-3.5">
            <div className="flex items-center gap-2">
              <h1 className="text-base font-bold tracking-tight text-slate-900">
                PDF-ZOWIS{" "}
                <span className="text-xs font-medium text-amber-700">v3.0</span>
              </h1>
              <span className="text-[11px] font-semibold uppercase tracking-wider px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-300/80">
                Product of Birkin
              </span>
            </div>
            <p className="text-xs text-slate-500">
              Zero-Opacity &amp; Dual-Layer Watermark Inspector &amp; Lossless Sanitizer
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMode("single")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${mode === "single"
                ? "bg-gradient-to-r from-amber-600 to-yellow-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200"
              }`}
          >
            <FileCheck2 className="w-3.5 h-3.5" /> Single Document
          </button>
          <button
            type="button"
            onClick={() => setMode("batch")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 transition ${mode === "batch"
                ? "bg-gradient-to-r from-amber-600 to-yellow-600 text-white shadow-sm"
                : "bg-amber-50 text-amber-900 hover:bg-amber-100 border border-amber-200"
              }`}
          >
            <Files className="w-3.5 h-3.5" /> Batch ZIP Mode
          </button>

          {sessionId && (
            <button
              type="button"
              onClick={handleWipeSession}
              className="px-3 py-1.5 rounded-lg text-xs font-medium bg-rose-50 border border-rose-200 text-rose-700 hover:bg-rose-100 flex items-center gap-1.5"
              title="Cryptographically zero-wipe RAM session"
            >
              <Trash2 className="w-3.5 h-3.5" /> Wipe Session
            </button>
          )}
        </div>
      </header>

      <main className="flex-1 max-w-7xl w-full mx-auto px-6 py-5 space-y-5">
        {errorBanner && (
          <div className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800 flex items-center gap-2.5">
            <AlertTriangle className="w-4 h-4 text-rose-600 shrink-0" />
            <span>{errorBanner}</span>
          </div>
        )}

        {passwordPromptFile && (
          <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 flex flex-wrap items-center gap-3">
            <Lock className="w-4 h-4 text-amber-700" />
            <span className="text-sm text-amber-950">
              Password required for <strong>{passwordPromptFile.name}</strong>:
            </span>
            <input
              type="password"
              value={passwordInput}
              onChange={(e) => setPasswordInput(e.target.value)}
              placeholder="PDF Password"
              className="rounded-lg border border-amber-300 bg-white px-3 py-1.5 text-sm text-slate-900"
            />
            <button
              type="button"
              onClick={() => handleUploadFiles([passwordPromptFile], passwordInput)}
              className="px-3 py-1.5 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-semibold text-white"
            >
              Unlock &amp; Inspect
            </button>
          </div>
        )}

        {mode === "batch" ? (
          <div className="space-y-4">
            <div className="rounded-xl border-2 border-dashed border-amber-300 bg-white p-6 text-center space-y-3 shadow-sm">
              <Files className="w-8 h-8 text-amber-600 mx-auto" />
              <div className="text-sm font-semibold text-slate-900">
                Select multiple PDFs for local RAM-only batch sanitization
              </div>
              <input
                type="file"
                accept="application/pdf"
                multiple
                onChange={(e) => setBatchFiles(Array.from(e.target.files ?? []))}
                className="text-xs text-slate-600"
              />
              {batchFiles.length > 0 && (
                <div className="text-xs text-slate-600">
                  {batchFiles.length} PDF(s) queued:{" "}
                  {batchFiles.map((f) => f.name).join(", ")}
                </div>
              )}
            </div>

            <SanitizeControls
              options={options}
              onChange={setOptions}
              pageRangeText={pageRangeText}
              onPageRangeTextChange={setPageRangeText}
              isDigitallySigned={false}
              isSanitizing={batchProcessing}
              onSanitize={handleBatchSubmit}
            />
          </div>
        ) : !report ? (
          <label className="block rounded-2xl border-2 border-dashed border-amber-300 hover:border-amber-500 bg-white p-14 text-center cursor-pointer transition shadow-sm">
            <input
              type="file"
              accept="application/pdf"
              multiple
              className="hidden"
              onChange={(e) => {
                const files = Array.from(e.target.files ?? []);
                if (files.length > 0) handleUploadFiles(files);
                e.target.value = "";
              }}
            />
            <Upload className="w-10 h-10 text-amber-600 mx-auto mb-3" />
            <div className="text-base font-semibold text-slate-900">
              {loading
                ? "Inspecting PDF AST & Streams..."
                : "Upload One or Multiple PDFs to Inspect (100% Local RAM)"}
            </div>
            <p className="text-xs text-slate-500 mt-1.5">
              Zero outbound telemetry. Select single or multiple files to inspect side-by-side, X-Ray, and sanitize.
            </p>
          </label>
        ) : (
          <>
            {/* Multi-File Document Queue Bar */}
            <div className="rounded-xl border border-amber-200/90 bg-white px-4 py-2.5 shadow-sm flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold text-amber-900 mr-1">
                  Files ({queue.length}):
                </span>
                {queue.map((doc) => {
                  const isActive = doc.id === activeDoc?.id;
                  const wmTotal =
                    doc.report.findings_summary.zero_opacity_watermarks_count +
                    doc.report.findings_summary.image_watermarks_count;
                  return (
                    <button
                      key={doc.id}
                      type="button"
                      onClick={() => handleSelectDoc(doc)}
                      className={`group flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs font-medium border transition ${
                        isActive
                          ? "bg-amber-600 text-white border-amber-600 shadow-sm"
                          : "bg-amber-50/70 text-slate-800 border-amber-200 hover:bg-amber-100/70"
                      }`}
                    >
                      {doc.sanitizedBytes ? (
                        <CheckCircle2
                          className={`w-3.5 h-3.5 ${
                            isActive ? "text-emerald-200" : "text-emerald-600"
                          }`}
                        />
                      ) : null}
                      <span className="max-w-[180px] truncate" title={doc.report.document_name}>
                        {doc.report.document_name}
                      </span>
                      <span
                        className={`px-1.5 py-0.2 rounded-full text-[10px] font-mono ${
                          isActive
                            ? "bg-amber-700/80 text-amber-100"
                            : "bg-amber-100 text-amber-900"
                        }`}
                      >
                        {wmTotal}
                      </span>
                      <span
                        role="button"
                        tabIndex={0}
                        onClick={(e) => handleRemoveDoc(doc, e)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            handleRemoveDoc(doc, e as unknown as React.MouseEvent);
                          }
                        }}
                        className={`rounded p-0.5 ${
                          isActive
                            ? "hover:bg-amber-700 text-amber-100"
                            : "hover:bg-amber-200 text-slate-500"
                        }`}
                        title="Remove & wipe from RAM"
                      >
                        <X className="w-3 h-3" />
                      </span>
                    </button>
                  );
                })}
              </div>

              <div className="flex items-center gap-2">
                <label className="px-3 py-1.5 rounded-lg text-xs font-medium bg-amber-50 border border-amber-300 text-amber-900 hover:bg-amber-100 cursor-pointer flex items-center gap-1.5">
                  <Plus className="w-3.5 h-3.5" /> Add PDFs
                  <input
                    type="file"
                    accept="application/pdf"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      const files = Array.from(e.target.files ?? []);
                      if (files.length > 0) handleUploadFiles(files);
                      e.target.value = "";
                    }}
                  />
                </label>

                {queue.length > 1 && (
                  <button
                    type="button"
                    disabled={!options.policy_acknowledged || batchProcessing}
                    onClick={handleSanitizeQueueZip}
                    title={
                      options.policy_acknowledged
                        ? "Sanitize all queued PDFs and download ZIP"
                        : "Check Governance Policy below first"
                    }
                    className={`px-3 py-1.5 rounded-lg text-xs font-semibold flex items-center gap-1.5 transition ${
                      !options.policy_acknowledged || batchProcessing
                        ? "bg-slate-200 text-slate-400 cursor-not-allowed"
                        : "bg-gradient-to-r from-amber-600 to-yellow-600 hover:from-amber-500 hover:to-yellow-500 text-white shadow-sm"
                    }`}
                  >
                    <Download className="w-3.5 h-3.5" />
                    {batchProcessing
                      ? "Processing ZIP..."
                      : `Sanitize All (${queue.length}) ZIP`}
                  </button>
                )}
              </div>
            </div>

            {/* Summary Cards */}
            <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
              <div className="rounded-xl border border-amber-200/90 bg-white p-3.5 shadow-sm">
                <div className="text-xs text-slate-500">Document</div>
                <div className="text-sm font-semibold text-slate-900 truncate mt-0.5" title={report.document_name}>
                  {report.document_name}
                </div>
                <div className="text-xs text-slate-500 mt-0.5">
                  {report.page_count} pages • PDF {report.pdf_version}
                </div>
              </div>

              <div className="rounded-xl border border-amber-200/90 bg-white p-3.5 shadow-sm">
                <div className="text-xs text-slate-500">Detected Watermarks</div>
                <div className="text-2xl font-bold text-rose-600 mt-0.5">
                  {report.findings_summary.zero_opacity_watermarks_count}
                  <span className="text-sm font-normal text-slate-500">
                    {" "}
                    text •{" "}
                    <span className="text-rose-600 font-bold">
                      {report.findings_summary.image_watermarks_count}
                    </span>{" "}
                    img
                  </span>
                </div>
                <div className="text-xs text-slate-500 truncate">
                  {report.findings_summary.classification}
                </div>
              </div>

              <div className="rounded-xl border border-amber-200/90 bg-white p-3.5 shadow-sm">
                <div className="text-xs text-slate-500">OCR Protected Blocks</div>
                <div className="text-2xl font-bold text-sky-600 mt-0.5">
                  {report.findings_summary.ocr_protected_blocks_count}
                </div>
                <div className="text-xs text-slate-500">
                  Risk: {report.findings_summary.ocr_layer_risk}
                </div>
              </div>

              <div className="rounded-xl border border-amber-200/90 bg-white p-3.5 shadow-sm">
                <div className="text-xs text-slate-500">Cryptographic &amp; Revision</div>
                <div className="text-sm font-semibold mt-1 flex items-center gap-1.5">
                  {report.is_digitally_signed ? (
                    <span className="text-amber-700 flex items-center gap-1">
                      <ShieldAlert className="w-4 h-4" /> Signed PDF
                    </span>
                  ) : (
                    <span className="text-emerald-700">Unsigned</span>
                  )}
                </div>
                <div className="text-xs text-slate-500 mt-0.5">
                  Incremental updates: {report.has_incremental_updates ? "Yes" : "No"}
                </div>
              </div>

              <div className="rounded-xl border border-amber-200/90 bg-white p-3.5 shadow-sm flex flex-col justify-between">
                <div className="text-xs text-slate-500">Quick Downloads</div>
                <div className="flex flex-wrap gap-1.5 mt-1.5">
                  <button
                    type="button"
                    onClick={handleDownloadXray}
                    className="px-2.5 py-1 rounded bg-rose-50 border border-rose-200 text-rose-700 text-xs font-medium hover:bg-rose-100 flex items-center gap-1"
                  >
                    <Download className="w-3 h-3" /> X-Ray
                  </button>
                  {sanitizedBytes && (
                    <button
                      type="button"
                      onClick={handleDownloadSanitized}
                      className="px-2.5 py-1 rounded bg-gradient-to-r from-amber-600 to-yellow-600 hover:from-amber-500 hover:to-yellow-500 text-white text-xs font-semibold flex items-center gap-1 shadow-sm"
                    >
                      <Download className="w-3 h-3" /> Clean PDF
                    </button>
                  )}
                </div>
              </div>
            </div>

            {/* Sanitize Verification Result Banner */}
            {sanitizeReport && (
              <div className="rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-3 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div className="flex items-center gap-2 text-emerald-900">
                  <CheckCircle2 className="w-4 h-4 text-emerald-600" />
                  <span>
                    Sanitized cleanly: removed{" "}
                    <strong>{sanitizeReport.removed_text_blocks}</strong> text blocks,{" "}
                    <strong>{sanitizeReport.removed_image_invocations}</strong> image tiles,{" "}
                    <strong>{sanitizeReport.removed_form_xobject_invocations}</strong> Form
                    XObjects, <strong>{sanitizeReport.removed_annotations}</strong> annotations,{" "}
                    <strong>{sanitizeReport.pruned_ext_gstates}</strong> orphaned ExtGStates.
                  </span>
                </div>
                <div className="font-mono text-emerald-800 font-medium">
                  Gate ({sanitizeReport.verification.mode} @ {sanitizeReport.verification.dpi} DPI):
                  MSE = {sanitizeReport.verification.max_mse} • SSIM ={" "}
                  {sanitizeReport.verification.min_ssim}
                </div>
              </div>
            )}

            {/* Viewer Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-200/90 bg-white px-4 py-2.5 shadow-sm">
              <div className="flex items-center gap-2 text-xs">
                <button
                  type="button"
                  disabled={pageNumber <= 1}
                  onClick={() => setPageNumber((p) => Math.max(1, p - 1))}
                  className="px-2.5 py-1 rounded bg-amber-50 border border-amber-200 text-amber-900 hover:bg-amber-100 disabled:opacity-40"
                >
                  Prev
                </button>
                <span className="font-mono text-slate-700 font-medium">
                  Page {pageNumber} / {numPages}
                </span>
                <button
                  type="button"
                  disabled={pageNumber >= numPages}
                  onClick={() => setPageNumber((p) => Math.min(numPages, p + 1))}
                  className="px-2.5 py-1 rounded bg-amber-50 border border-amber-200 text-amber-900 hover:bg-amber-100 disabled:opacity-40"
                >
                  Next
                </button>
              </div>

              {sanitizedBytes && (
                <div className="flex items-center gap-1.5 text-xs">
                  <span className="text-slate-500">Left Pane:</span>
                  <button
                    type="button"
                    onClick={() => setLeftView("original")}
                    className={`px-2.5 py-1 rounded font-medium ${leftView === "original"
                        ? "bg-amber-600 text-white"
                        : "bg-amber-50 border border-amber-200 text-amber-900"
                      }`}
                  >
                    Original
                  </button>
                  <button
                    type="button"
                    onClick={() => setLeftView("sanitized")}
                    className={`px-2.5 py-1 rounded font-medium ${leftView === "sanitized"
                        ? "bg-emerald-600 text-white"
                        : "bg-amber-50 border border-amber-200 text-amber-900"
                      }`}
                  >
                    Sanitized
                  </button>
                </div>
              )}

              <div className="flex items-center gap-2 text-xs">
                <button
                  type="button"
                  onClick={() => setScale((s) => Math.max(0.5, +(s - 0.15).toFixed(2)))}
                  className="p-1.5 rounded bg-amber-50 border border-amber-200 text-amber-900 hover:bg-amber-100"
                  title="Zoom Out"
                >
                  <ZoomOut className="w-3.5 h-3.5" />
                </button>
                <span className="font-mono w-12 text-center text-slate-700 font-medium">
                  {Math.round(scale * 100)}%
                </span>
                <button
                  type="button"
                  onClick={() => setScale((s) => Math.min(2.5, +(s + 0.15).toFixed(2)))}
                  className="p-1.5 rounded bg-amber-50 border border-amber-200 text-amber-900 hover:bg-amber-100"
                  title="Zoom In"
                >
                  <ZoomIn className="w-3.5 h-3.5" />
                </button>
              </div>
            </div>

            {/* Side-by-Side Normal vs X-Ray View */}
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
              <PdfPane
                title={leftView === "sanitized" ? "Sanitized View" : "Normal View"}
                badgeText={leftView === "sanitized" ? "Clean Stream" : "Original"}
                badgeTone={leftView === "sanitized" ? "emerald" : "slate"}
                pdfBytes={leftView === "sanitized" && sanitizedBytes ? sanitizedBytes : originalBytes}
                pageNumber={pageNumber}
                scale={scale}
                onNumPages={setNumPages}
              />
              <PdfPane
                title="X-Ray Watermark View"
                badgeText="#FF0055 Reveal (0.75 α)"
                badgeTone="crimson"
                pdfBytes={xrayBytes}
                pageNumber={pageNumber}
                scale={scale}
              />
            </div>

            <SanitizeControls
              options={options}
              onChange={setOptions}
              pageRangeText={pageRangeText}
              onPageRangeTextChange={setPageRangeText}
              isDigitallySigned={report.is_digitally_signed}
              isSanitizing={sanitizing}
              onSanitize={() => executeSanitize(false)}
            />

            <FindingsTable report={report} onExportReport={handleExportReport} />
          </>
        )}
      </main>

      <footer className="border-t border-amber-200/80 bg-white/90 px-6 py-3 text-xs text-slate-600 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-amber-800">Product of Birkin</span>
          <span className="text-amber-300">•</span>
          <span>PDF-ZOWIS Enterprise Document Sanitizer</span>
        </div>
        <div>
          Developed by{" "}
          <span className="font-semibold text-slate-900">
            Lakhwinder Singh, Shivansh Singh
          </span>
        </div>
      </footer>

      {/* Signed PDF Confirmation Modal (FR-1.3 / TC-06) */}
      {showSignedModal && report && (
        <div className="fixed inset-0 z-50 bg-slate-900/50 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="max-w-md w-full rounded-2xl border border-amber-300 bg-white p-6 space-y-4 shadow-2xl">
            <div className="flex items-center gap-2.5 text-amber-700">
              <ShieldAlert className="w-6 h-6 shrink-0" />
              <h3 className="text-base font-bold">Cryptographic Signature Warning</h3>
            </div>
            <p className="text-xs text-slate-600 leading-relaxed">
              This PDF contains active digital signature field(s):{" "}
              <strong className="text-amber-800">
                {report.signature_fields.join(", ") || "/Perms lock"}
              </strong>
              . Sanitizing the content stream will modify document bytes and{" "}
              <strong>invalidate cryptographic verification</strong>.
            </p>
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowSignedModal(false)}
                className="px-3.5 py-2 rounded-lg bg-slate-100 hover:bg-slate-200 text-slate-700 text-xs font-medium"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => executeSanitize(true)}
                className="px-3.5 py-2 rounded-lg bg-amber-600 hover:bg-amber-500 text-xs font-semibold text-white"
              >
                Acknowledge &amp; Sanitize Copy
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
