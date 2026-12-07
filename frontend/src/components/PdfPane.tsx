import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

interface PdfPaneProps {
  title: string;
  badgeText?: string;
  badgeTone?: "slate" | "crimson" | "emerald";
  pdfBytes: Uint8Array | null;
  pageNumber: number;
  scale: number;
  onNumPages?: (n: number) => void;
}

export const PdfPane: React.FC<PdfPaneProps> = ({
  title,
  badgeText,
  badgeTone = "slate",
  pdfBytes,
  pageNumber,
  scale,
  onNumPages,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [doc, setDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    let loadedDoc: pdfjsLib.PDFDocumentProxy | null = null;

    if (!pdfBytes) {
      setDoc(null);
      return;
    }

    setError(null);
    const copy = new Uint8Array(pdfBytes);
    const task = pdfjsLib.getDocument({ data: copy });
    task.promise
      .then((d) => {
        if (cancelled) {
          d.destroy();
          return;
        }
        loadedDoc = d;
        setDoc(d);
        onNumPages?.(d.numPages);
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to load PDF");
        }
      });

    return () => {
      cancelled = true;
      if (loadedDoc) {
        loadedDoc.destroy();
      }
    };
  }, [pdfBytes]);

  useEffect(() => {
    if (!doc || !canvasRef.current) return;
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;

    const safePage = Math.max(1, Math.min(pageNumber, doc.numPages));
    setRendering(true);

    doc
      .getPage(safePage)
      .then((page) => {
        if (cancelled || !canvasRef.current) return;
        const viewport = page.getViewport({ scale });
        const canvas = canvasRef.current;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        canvas.width = Math.floor(viewport.width);
        canvas.height = Math.floor(viewport.height);

        renderTask = page.render({ canvasContext: ctx, viewport });
        return renderTask.promise;
      })
      .then(() => {
        if (!cancelled) setRendering(false);
      })
      .catch((err) => {
        if (!cancelled && err?.name !== "RenderingCancelledException") {
          setError(err instanceof Error ? err.message : "Render failed");
          setRendering(false);
        }
      });

    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [doc, pageNumber, scale]);

  const badgeCls =
    badgeTone === "crimson"
      ? "bg-rose-50 text-rose-700 border-rose-200"
      : badgeTone === "emerald"
        ? "bg-emerald-50 text-emerald-700 border-emerald-200"
        : "bg-amber-50 text-amber-800 border-amber-200";

  return (
    <div className="flex flex-col rounded-xl border border-amber-200/90 bg-white shadow-sm overflow-hidden">
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-amber-100 bg-gradient-to-r from-amber-50/70 to-white">
        <div className="flex items-center gap-2">
          <span className="text-sm font-semibold text-slate-900">{title}</span>
          {badgeText && (
            <span className={`text-xs px-2 py-0.5 rounded-full border ${badgeCls}`}>
              {badgeText}
            </span>
          )}
        </div>
        {rendering && <span className="text-xs text-amber-700">Rendering...</span>}
      </div>

      <div className="flex-1 overflow-auto p-4 bg-amber-50/25 flex items-start justify-center min-h-[520px] max-h-[680px]">
        {error ? (
          <div className="text-sm text-rose-600 p-4">{error}</div>
        ) : !pdfBytes ? (
          <div className="text-sm text-slate-400 self-center">No PDF loaded</div>
        ) : (
          <canvas
            ref={canvasRef}
            className="shadow-md rounded border border-amber-200/80 bg-white max-w-full h-auto"
          />
        )}
      </div>
    </div>
  );
};
