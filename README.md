# PDF-ZOWIS — PDF Zero-Opacity Watermark Inspector & Sanitizer

PDF-ZOWIS inspects, visualizes ("X-Ray Mode"), and losslessly sanitizes zero-opacity and near-zero-opacity text watermarks (`/ca 0`, `/CA 0`, `3 Tr`, transparent `/SMask`, and Form XObjects) directly in PDF content streams without rasterization.

## Features

- **Stateful Content Stream & Form XObject AST Engine:** Tracks `q`/`Q` graphics state stacks, `CTM`/`Tm` affine matrices, `/ExtGState` alpha dictionaries, color spaces, and `/ToUnicode` CMap font decoding.
- **OCR Layer Guard (NFR-5.6):** Protects horizontal (`0°`) invisible OCR text on scanned/image-backed pages by default while flagging tiled/rotated tracking watermarks.
- **Auxiliary Watermark & Metadata Audit:** Inspects `/Info`, XMP `/Metadata`, `/OCProperties` (OCGs), and zero-opacity `/Annots` (`/Watermark`, `/Stamp`, `/FreeText`).
- **X-Ray Forensic Reveal Mode:** Clones PDFs in memory with `#FF0055` crimson (`0.75` opacity) overlays for side-by-side verification in PDF.js.
- **Fail-Closed 150 DPI Visual Gate:** Computes pixel-wise MSE and SSIM before vs. after sanitization via `pypdfium2` + `NumPy`, rolling back automatically if `MSE > 0.0` (unless explicitly overridden).
- **Digital Signature & Incremental Update Protection:** Detects `/AcroForm` `/Sig` & `/Perms` locks prior to modification and rewrites a clean single-revision `xref` table.
- **100% Local / RAM-Only Ephemeral Sessions:** Zero outbound telemetry, zero-byte memory wiping on session close/download, and metadata-only JSONL audit logging.

## Quick Start

### Backend & CLI (Python 3.12)

```powershell
.venv\Scripts\python.exe -m pip install -e ".[dev]"
.venv\Scripts\python.exe -m pytest -v
```

CLI examples:

```powershell
# Inspect a PDF (JSON / Markdown / CSV)
.venv\Scripts\pdf-zowis.exe inspect sample.pdf --format json

# Generate X-Ray preview PDF
.venv\Scripts\pdf-zowis.exe xray sample.pdf -o sample_xray.pdf

# Sanitize cleanly with 150 DPI MSE == 0.0 verification
.venv\Scripts\pdf-zowis.exe sanitize sample.pdf -o sample_clean.pdf --acknowledge-policy

# Start local FastAPI server (serves built frontend if frontend/dist exists)
.venv\Scripts\pdf-zowis.exe serve --host 127.0.0.1 --port 8000
```

### Frontend UI (React + TypeScript + Tailwind + PDF.js)

```powershell
cd frontend
npm install
npm run build   # production bundle served automatically by `pdf-zowis serve`
npm run dev     # or dev server on :5173 proxying /api to :8000
```
