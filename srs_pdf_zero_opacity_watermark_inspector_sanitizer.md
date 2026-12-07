# Software Requirements Specification (SRS)
## Project: PDF Zero-Opacity Watermark Inspector & Sanitizer (PDF-ZOWIS)

| Document Attribute | Details |
| :--- | :--- |
| **Document Version** | 1.0 |
| **Date** | December 4, 2026 |
| **Standard Reference** | IEEE 830 / ISO/IEC/IEEE 29148 |
| **Target Artifact** | ISO 32000-1 / 32000-2 (PDF 1.4 – 2.0) Documents |

---

## 1. Introduction

### 1.1 Purpose
This Software Requirements Specification (SRS) defines the functional, non-functional, architectural, and algorithmic requirements for **PDF-ZOWIS**—an application designed to inspect, detect, visualize, and selectively sanitize **Zero-Opacity Text Watermarks** (invisible recipient-specific tracking watermarks) embedded within PDF page content streams and Form XObjects.

### 1.2 Scope
Unlike raster-based watermark tools that rely on pixel inpainting, PDF-ZOWIS operates directly on the **Abstract Syntax Tree (AST) and Operator Stream** of PDF documents. Specifically, the software will:
1. Parse page resource dictionaries (`/Resources` $\rightarrow$ `/ExtGState`) to identify zero-opacity or near-zero-opacity graphics states (`/ca 0`, `/CA 0`).
2. Execute a stateful PDF content stream interpreter to track active graphics states (`q`, `Q`, `gs`), text matrices (`Tm`, `cm`), colors (`sc`, `scn`, `rg`, `g`), and text-showing operators (`Tj`, `TJ`, `'`, `"`).
3. Detect invisible tiled tracking strings (e.g., rotated $45^\circ$ light-gray text rendered under `/ca 0`), alongside invisible text rendering modes (`3 Tr`) and metadata watermarks.
4. Provide a **Forensic Audit & Visualization UI** (highlighting hidden watermarks visibly over rendered pages) and a **Lossless Stream Sanitizer** that strips unauthorized/unwanted tracking objects from authorized corporate documents without rasterizing or degrading vector text, fonts, or tables.

### 1.3 Definitions, Acronyms, and Abbreviations
* **AST:** Abstract Syntax Tree representation of PDF indirect objects, dictionaries, arrays, and streams.
* **Content Stream:** A PDF stream object whose data consists of sequences of instructions (operators and operands) describing the graphical elements to be painted on a page.
* **`ExtGState`:** Extended Graphics State dictionary in a PDF Resource dictionary specifying transparency, blend modes, and stroke parameters.
* **`/ca` & `/CA`:** PDF `ExtGState` keys defining non-stroking (fill) opacity and stroking opacity respectively, bounded in $[0.0, 1.0]$.
* **Text Rendering Mode (`Tr`):** PDF operator controlling whether text glyphs are filled (`0`), stroked (`1`), clipped, or invisible (`3`).
* **Form XObject:** A self-contained content stream (`/Subtype /Form`) that can be referenced multiple times on pages to implement tiled watermarks.
* **QPDF / pikepdf:** C++ / Python libraries used for lossless structural manipulation of PDF object trees and stream decompression (`FlateDecode`).

---

## 2. Overall Description

### 2.1 Target Threat / Artifact Profile
The primary target pattern observed in enterprise financial/legal documents (such as the Huntington reference profile) exhibits the following internal signature:

| Property | Observed PDF Internal Signature | Detection Generalized Rule |
| :--- | :--- | :--- |
| **Resource Dictionary** | `/gs2 << /Type /ExtGState /CA 0 /ca 0 >>` | Any `/ExtGState` entry where `/ca` $\le \epsilon$ (default $\epsilon = 0.02$) or `/CA` $\le \epsilon$, OR text mode `3 Tr`. |
| **State Invocation** | `/gs2 gs` prior to `BT ... ET` | Stateful tracking of active graphics state across `q` (save) and `Q` (restore) stacks. |
| **Font & Color** | `/F6 20 Tf`, `/DeviceRGB cs`, `0.82745 0.82745 0.82745 sc` | Captures font resource ID, point size, and `#D3D3D3` ($211/255 \approx 0.82745$) color space values. |
| **Transformation** | `0.70711 0.70711 -0.70711 0.70711 x y Tm` | Affine matrix $[a\ b\ c\ d\ e\ f]$ where $\theta = \text{atan2}(b, a) \approx 45^\circ$ ($\cos 45^\circ \approx 0.70711$). |
| **Payload Operator** | `(Submitted to ... - Ref ...) Tj` or `[...] TJ` | Repeated tiled text objects (`BT ... ET`) across $N$ pages. |

### 2.2 Product Perspective
PDF-ZOWIS will be built as a modular core engine (**Core SDK / CLI**) paired with a **Web Application (FastAPI + React UI)** capable of running 100% locally/on-premise (air-gapped) to ensure confidential financial and legal PDFs never leave corporate infrastructure.

### 2.3 User Classes and Characteristics
1. **Document Security & Compliance Analysts:** Inspect incoming/outgoing deal documents to audit embedded tracking strings, recipient IDs, and metadata leaks before external distribution or archival.
2. **Legal / M&A Operations Teams:** Require batch inspection and clean sanitization of legitimately owned internal documents where legacy DMS/VDR watermarks interfere with OCR, RAG/LLM text extraction pipelines, or downstream indexing.
3. **Engineering / AI Pipeline Integrators:** Consume the REST API or CLI to strip zero-opacity watermarks before feeding PDFs into document chunkers (preventing invisible tracking strings from polluting vector embeddings).

### 2.4 Assumptions and Governance Constraints
* **Authorized Use Only:** The system includes audit logging and policy acknowledgments ensuring users only sanitize documents they are legally authorized to modify.
* **Cryptographic Signatures:** If a PDF contains an active cryptographic Digital Signature (`/ByteRange` and `/Contents` in `/AcroForm` `/Sig`), modifying any byte of the content stream invalidates the signature. The system **must** detect digital signatures beforehand and warn the user.

---

## 3. System Architecture

### 3.1 High-Level Pipeline
1. **Ingestion & Integrity Validator:** Checks PDF header, cross-reference (`xref`) table/stream, encryption status, and Digital Signatures.
2. **Decompression & Object Graph Parser:** Inflates compressed content streams (`/FlateDecode`, `/ASCII85Decode`) across all Pages and nested `/XObject` (`/Subtype /Form`) streams.
3. **Stateful Graphics & Text Interpreter:** Simulates the PDF graphics state machine stack (`GraphicsStateStack`) without rasterizing pixels.
4. **Heuristic & Rule Classification Engine:** Scores every `BT ... ET` text block and XObject based on opacity, render mode, rotation angle, cross-page repetition frequency, and spatial tiling.
5. **Dual Output Pipeline:**
   * **Forensic Preview Generator:** Clones the PDF in memory and rewrites `/ca 0` $\rightarrow$ `/ca 0.85` with high-contrast magenta/red fill (`1 0 0 rg`) so the user can visually see every hidden watermark on screen.
   * **Lossless Stream Rewriter:** Excises targeted `BT ... ET` blocks (while preserving surrounding state operators so subsequent visible content is unaffected), cleans orphaned `/ExtGState` and `/Font` entries, and scrubs XMP/Info metadata.

---

## 4. Functional Requirements

### 4.1 Module 1: PDF Ingestion & Pre-Flight Analysis
* **FR-1.1 (PDF Version Compatibility):** The system shall support PDF versions 1.3 through 2.0, including traditional `xref` tables, cross-reference streams, and linearized PDFs.
* **FR-1.2 (Encryption Handling):** The system shall detect password-protected or owner-encrypted PDFs (`Standard` security handler) and prompt for decryption credentials if required for stream parsing.
* **FR-1.3 (Digital Signature Detection):** Prior to sanitization, the system shall inspect `/AcroForm` signature fields and `Perms` dictionaries. If signed, the UI shall display a high-severity warning that sanitization will invalidate cryptographic verification.

### 4.2 Module 2: Stateful Content Stream & Resource Detection Engine
* **FR-2.1 (`ExtGState` Transparency Audit):** For every page and Form XObject, the parser shall enumerate all `/Resources/ExtGState` dictionaries and flag states where:
  * Non-stroking alpha `/ca` $\le \tau_{\text{alpha}}$ (configurable default: $0.05$, exact match flag at $0.0$).
  * Stroking alpha `/CA` $\le \tau_{\text{alpha}}$.
  * Soft mask `/SMask` is set to a fully transparent luminosity/alpha backdrop.
* **FR-2.2 (Graphics State Stack Simulation):** The stream parser shall maintain a LIFO state stack tracking `q` (push graphics state) and `Q` (pop graphics state) across concatenated page content streams (when `/Contents` is an array of streams) so active `/gs` state inheritance is resolved accurately.
* **FR-2.3 (Text Object Extraction & Decoding):** For every `BT ... ET` block governed by a zero/low-opacity state or invisible rendering mode (`3 Tr`), the engine shall decode glyph strings from `Tj`, `TJ`, `'`, and `"` using the active font's `/ToUnicode` CMap or standard encoding (`/WinAnsiEncoding`, `/MacRomanEncoding`).
* **FR-2.4 (Geometric & Color Profiling):** For each flagged text block, the engine shall compute:
  * Effective transformation matrix $M_{\text{eff}} = T_m \times CTM$, extracting rotation $\theta = \text{atan2}(b, a) \cdot \frac{180}{\pi}$ and effective font scale $s = \sqrt{a^2 + b^2} \cdot \text{font\_size}$.
  * Active color space (`/DeviceRGB`, `/DeviceGray`, `/DeviceCMYK`, `/ICCBased`) and normalized hex color (e.g., `#D3D3D3`).
* **FR-2.5 (Recursive Form XObject Inspection):** Because many PDF generators store tiled watermarks inside a reusable `/Form` XObject invoked via `/Fm0 Do`, the parser shall recursively inspect XObject streams while inheriting the parent page's graphics state at the point of the `Do` operator.
* **FR-2.6 (Cross-Page Tiling & Frequency Correlation):** The engine shall group identical or regex-similar extracted strings across all pages, reporting exact occurrence counts per page, bounding coordinates, and pattern classifications (e.g., *Recipient Tracking Watermark*, *Hidden OCR Layer*, *Invisible Layout Spacer*).

### 4.3 Module 3: Auxiliary Watermark & Metadata Scanner
* **FR-3.1 (Document Metadata Audit):** Inspect both the legacy Document Information Dictionary (`/Info`: `/Author`, `/Creator`, `/Subject`, `/Keywords`, custom keys) and `/Metadata` XMP XML packets for tracking identifiers or recipient strings.
* **FR-3.2 (Optional Content Groups / Layers):** Inspect `/OCProperties` (`/OCGs`) for watermark layers marked `/Visible /OFF` or `/PrintState /ON`.
* **FR-3.3 (Annotation & Stamp Inspection):** Scan page `/Annots` arrays for `/Watermark`, `/Stamp`, or `/FreeText` annotations with zero opacity (`/CA 0`).

### 4.4 Module 4: Forensic Visualization ("X-Ray Mode")
* **FR-4.1 (Visual Reveal Mode):** The application shall generate a non-destructive preview rendering where detected zero-opacity text blocks have their `/ca` overridden to $0.75$ and color overridden to `#FF0055` (high-visibility crimson), allowing analysts to visually verify the exact diagonal tiled layout before removal.
* **FR-4.2 (Structured Audit Report):** Export a JSON, CSV, or Markdown forensic report detailing every detected watermark string, page range, `ExtGState` dictionary name (e.g., `/gs2`), font name (`/F6`), rotation ($45^\circ$), color (`#D3D3D3`), and instance count.

### 4.5 Module 5: Safe Stream Sanitization & Reconstruction
* **FR-5.1 (Selective AST / Operator Removal):** Users shall be able to remove watermarks selectively by:
  * Exact string or Regular Expression match (e.g., `Submitted to .* - Ref \d+`).
  * Graphics state rule (e.g., all text objects rendered under `/ca == 0` and rotation $\theta \in [30^\circ, 60^\circ]$).
  * Page range selection.
* **FR-5.2 (State-Safe Excision):** When removing a `BT ... ET` watermark block, the rewriter **shall not** blindly delete state-modifying operators (`gs`, `cs`, `sc`, `cm`, `Tf`) outside `BT ... ET` if subsequent legitimate page objects depend on them. Instead, it shall either:
  1. Remove only the targeted `BT ... ET` sequence if isolated inside its own `q ... Q` wrapper, OR
  2.surgically excise only the `BT ... ET` operator group while leaving valid state transitions intact for downstream drawing instructions.
* **FR-5.3 (Resource & Orphan Garbage Collection):** Optionally prune unreferenced `/ExtGState` entries (e.g., `/gs2`), unreferenced font subsets, and empty Form XObjects, followed by re-compressing streams with `FlateDecode` and rebuilding a clean `xref` table (eliminating incremental-save history where old streams might linger).
* **FR-5.4 (Visible Content Verification Gate):** Post-sanitization, the system shall render every modified page to an in-memory bitmap at $150\text{ DPI}$ (before vs. after) and compute the Pixel-wise Mean Squared Error ($\text{MSE}$) and Structural Similarity Index ($\text{SSIM}$):
  $$\text{MSE} = \frac{1}{W \cdot H \cdot C} \sum_{x,y,c} \left( I_{\text{orig}}(x,y,c) - I_{\text{clean}}(x,y,c) \right)^2$$
  Because removed watermarks had $0\%$ opacity, the expected visual difference is $\text{MSE} = 0.0$ ($\text{SSIM} = 1.0000$). Any $\text{MSE} > 0$ triggers an immediate rollback warning indicating a visible element was inadvertently affected.

---

## 5. Non-Functional Requirements

### 5.1 Performance & Scalability
* **NFR-5.1 (Throughput):** Parsing and sanitizing a standard 15-page text/vector PDF (matching the Huntington profile) shall complete in **$< 500\text{ ms}$**; a 500-page financial prospectus shall complete in **$< 8\text{ seconds}$** on a standard 4-core CPU.
* **NFR-5.2 (Memory Footprint):** Stream processing shall operate page-by-page without loading uncompressed multi-hundred-megabyte image XObjects into RAM, keeping peak memory under $512\text{ MB}$ per worker.

### 5.2 Security & Privacy
* **NFR-5.3 (Zero External Telemetry):** All PDF parsing, text decoding, and sanitization must execute strictly locally/on-premise with zero outbound network calls.
* **NFR-5.4 (Ephemeral Storage):** Uploaded files in Web/API mode shall be processed in encrypted tmpfs/RAM disks and cryptographically wiped immediately upon session termination or download.
* **NFR-5.5 (Malformed PDF Resilience):** Defend against PDF zip-bombs (decompression bombs) and circular indirect object references by enforcing stream decompression size caps (e.g., $100\text{ MB}$ per single content stream) and recursion depth limits ($d_{\max} = 16$).

### 5.3 Accuracy & False-Positive Prevention
* **NFR-5.6 (OCR Layer Protection):** Scanned PDFs with searchable OCR seamlessly use invisible text (`3 Tr` or `/ca 0`) aligned horizontally ($0^\circ$) over scanned page images. The heuristic classifier **must distinguish** legitimate full-page OCR layers from tiled tracking watermarks (using phrase repetition, diagonal rotation $\theta \neq 0^\circ$, and underlying image-only page detection) and default to **preserving** OCR text unless explicitly overridden.

---

## 6. Recommended Technology Stack

| Layer | Recommended Technology | Rationale |
| :--- | :--- | :--- |
| **Core PDF Engine** | **Python 3.12 + `pikepdf` (libqpdf)** | Industry-standard C++ backed AST manipulation, handles stream decompression, tokenizing (`pikepdf.parse_content_stream`), and lossless serialization cleanly. |
| **Font / CMap Decoding** | **`pypdf` / `pdfminer.six` CMap utilities** | Reliable `/ToUnicode` and CIDFont glyph-to-UTF-8 translation for obfuscated watermark fonts. |
| **Visual Verification Gate** | **`pypdfium2` or `PyMuPDF` (`fitz`) + `NumPy`** | Ultra-fast raster rendering for pixel-exact $\text{MSE} == 0$ regression checks and "X-Ray Mode" previews. |
| **Backend API** | **FastAPI + Pydantic v2** | Asynchronous REST endpoints for batch document upload, JSON forensic reports, and sanitized file streaming. |
| **Frontend UI** | **React + TypeScript + Tailwind CSS + PDF.js** | Side-by-side "Normal View" vs. "X-Ray Watermark View" with interactive rule toggles and audit report export. |

---

## 7. Core Detection & Sanitization Algorithm Specification

### 7.1 Stateful Stream Processing Pseudocode
```text
ALGORITHM InspectAndSanitizePage(page, mode, target_rules):
  1. ext_gstates <- ParseExtGStateAlphaMap(page.Resources.ExtGState)
     // Maps e.g. "/gs2" -> { ca: 0.0, CA: 0.0 }

  2. state_stack <- Stack()
     current_state <- { ca: 1.0, CA: 1.0, Tr: 0, CTM: IdentityMatrix(), font: None, color: None }
     instructions <- ParseContentStream(page.Contents)
     output_instructions <- []

  3. i <- 0
     WHILE i < length(instructions):
       op, operands <- instructions[i]

       IF op == "q":
         state_stack.push(Clone(current_state))
         output_instructions.append((op, operands))
       ELSE IF op == "Q":
         current_state <- state_stack.pop()
         output_instructions.append((op, operands))
       ELSE IF op == "gs":
         gs_name <- operands[0]
         IF gs_name IN ext_gstates:
           UpdateAlpha(current_state, ext_gstates[gs_name])
         output_instructions.append((op, operands))
       ELSE IF op == "Tr":
         current_state.Tr <- operands[0]
         output_instructions.append((op, operands))
       ELSE IF op == "cm":
         current_state.CTM <- MultiplyMatrix(OperandsToMatrix(operands), current_state.CTM)
         output_instructions.append((op, operands))
       ELSE IF op == "BT":
         // Capture entire BT ... ET text object subsequence
         bt_block, end_idx <- CollectUntilET(instructions, start=i)
         block_meta <- EvaluateTextBlock(bt_block, current_state, page.Resources.Font)

         IF IsZeroOpacityWatermark(block_meta, current_state) AND MatchesRules(block_meta, target_rules):
           RecordAuditFinding(page.number, block_meta)
           IF mode == "SANITIZE":
             // Omit BT ... ET block completely; surrounding state remains intact
             i <- end_idx + 1
             CONTINUE
           ELSE IF mode == "XRAY_PREVIEW":
             output_instructions.append(RewriteBlockVisible(bt_block))
             i <- end_idx + 1
             CONTINUE

         output_instructions.extend(bt_block)
         i <- end_idx + 1
         CONTINUE
       ELSE:
         UpdateColorOrFontState(current_state, op, operands)
         output_instructions.append((op, operands))

       i <- i + 1

  4. IF mode IN ["SANITIZE", "XRAY_PREVIEW"]:
       page.Contents <- UnparseContentStream(output_instructions)
```

---

## 8. API & Data Schema Specification

### 8.1 Forensic Inspection Response Payload (`POST /api/v1/inspect`)
```json
{
  "document_name": "Huntington_Briefing.pdf",
  "page_count": 15,
  "is_digitally_signed": false,
  "has_incremental_updates": false,
  "findings_summary": {
    "zero_opacity_watermarks_count": 135,
    "unique_payloads": [
      "Submitted to Birkin Capital - 12/03/2026 - Ref 2244773"
    ],
    "classification": "RECIPIENT_TILED_TRACKING_WATERMARK",
    "ocr_layer_risk": "NONE"
  },
  "detailed_occurrences": [
    {
      "page": 1,
      "ext_gstate_id": "/gs2",
      "fill_opacity_ca": 0.0,
      "stroke_opacity_CA": 0.0,
      "text_render_mode_Tr": 0,
      "font_id": "/F6",
      "font_size_pt": 20.0,
      "color_hex": "#D3D3D3",
      "rotation_deg": 45.0,
      "instances_on_page": 9,
      "decoded_text": "Submitted to Birkin Capital - 12/03/2026 - Ref 2244773"
    }
  ]
}
```

---

## 9. Acceptance Criteria & Test Matrix

| Test ID | Scenario | Input Artifact | Expected Outcome |
| :--- | :--- | :--- | :--- |
| **TC-01** | **Huntington Profile Detection** | 15-page PDF with `/gs2 << /ca 0 /CA 0 >>`, $45^\circ$ `Tm`, `#D3D3D3`, 20pt tiled text. | Detects 100% of tiled instances across all 15 pages; decodes exact recipient string, font, angle, and color. |
| **TC-02** | **Lossless Stream Sanitization** | Same 15-page PDF run through `SANITIZE` mode. | All hidden watermark text blocks removed from text extraction (`pdftotext` returns 0 matches); visual $\text{MSE} == 0.0$ across all 15 pages. |
| **TC-03** | **Shared Graphics State Safety** | PDF where `/gs2 gs` is followed by watermark `BT...ET`, then `/gs1 gs` and visible body `BT...ET`. | Only watermark `BT...ET` is removed; visible body text renders identically without missing glyphs or altered opacity. |
| **TC-04** | **Searchable Scanned OCR Guard** | Scanned 10-page contract with horizontal (`0°`) invisible OCR layer (`3 Tr` or `/ca 0`). | Classified as `SEARCHABLE_OCR_LAYER`; skipped by default sanitization rules so document searchability is preserved. |
| **TC-05** | **Incremental Save History Scrub** | PDF where watermark was added in a secondary PDF revision (`%%EOF` append). | Output file writes a fresh single-revision `xref` table; binary `strings` / hex inspection confirms zero residual payload strings. |
| **TC-06** | **Signed PDF Protection** | Cryptographically signed PDF containing invisible tracking text. | Pre-flight check flags signature presence and blocks automatic overwrite without explicit confirmation. |