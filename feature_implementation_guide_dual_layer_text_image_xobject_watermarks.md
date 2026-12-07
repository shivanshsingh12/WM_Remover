# Feature Implementation Guide: Dual-Layer Semi-Transparent & Image XObject Watermarks (v2.0 Upgrade)

| Attribute | Details |
| :--- | :--- |
| **Feature Target** | PDF-ZOWIS v2.0 Extension ("Visions PDF" Dual-Watermark Profile) |
| **Base Architecture** | Extends `srs_pdf_watermark_sanitizer.md` (v1.0) |
| **Core Stack** | Python 3.12+, `pikepdf` (AST & Stream Rewriting), `pypdfium2` / `PyMuPDF` (Preview & Verification) |

---

## 1. Architectural Shift: What Changes from v1.0 to v2.0?

Your existing v1.0 application was designed for **Zero-Opacity Text Watermarks** ($\alpha = 0$). Upgrading it to handle the **Visions PDF** profile introduces three critical engineering differences that must be accounted for in your code:

| Component | v1.0 (Huntington Profile) | v2.0 Upgrade (Visions Profile) | Required Code Change |
| :--- | :--- | :--- | :--- |
| **Layer A: Text Opacity** | `/ca 0` ($0\%$ opacity) | `/ca .3` ($30\%$ opacity), $3 \times 3$ grid ($9/\text{page}$), multiline | Expand alpha threshold from $\alpha \le 0.02$ to $\alpha \in [0.0, 0.65]$ **combined** with rotation ($\theta \approx 45^\circ$) and tiling count ($N \ge 3$) so normal gray body text isn't falsely flagged. |
| **Layer B: Image XObject** | Not handled (Text `BT...ET` only) | `/Im2 Do` ($400 \times 245$ px), `/SMask` + `/ca .4`, $4 \times 4$ grid ($16/\text{page}$) | Add `/Resources/XObject` scanner (`/Subtype /Image` + `/SMask` check) and intercept the `Do` operator inside `q ... cm ... Do ... Q` blocks. |
| **Verification Gate** | Strict $\text{MSE} == 0.0$ check | Visible watermark removal ($\text{MSE} > 0$ expected!) | Replace global $\text{MSE} == 0$ assertion with a **Masked Non-Watermark Region Verification Gate** (verifying pixels *outside* the removed watermark bounding boxes remain $100\%$ identical). |

---

## 2. Internal PDF Stream Anatomy of Both Layers

Understanding how PDF generators write these two layers into the page content stream ensures your stream parser removes them cleanly without breaking downstream page layout.

### Layer A: Semi-Transparent Multi-Line Text (`BT ... ET`)
Notice that because the text has 3 lines (`Submitted to Birkin Capital`, `12/03/2026`, `Ref 2244616`), PDF generators either emit 3 separate `Tj` calls separated by `Td`/`TL`/`T*` inside one `BT ... ET` block, or 3 adjacent `BT ... ET` blocks:

```pdf
q
/gs_text gs                        % /ExtGState << /Type /ExtGState /ca 0.3 >>
BT
/F2 20 Tf                          % NotoSans-Regular, 20pt
0.82745 0.82745 0.82745 sc         % RGB(211, 211, 211)
0.70711 0.70711 -0.70711 0.70711 120 250 Tm
(Submitted to Birkin Capital) Tj
0 -24 Td
(12/03/2026) Tj
0 -24 Td
(Ref 2244616) Tj
ET
Q
```

### Layer B: Tiled Image XObject (`q ... cm ... /Im2 Do ... Q`)
Unlike text, PDF images are always painted in a $1 \times 1$ unit square and scaled/rotated using the **Current Transformation Matrix (`cm`)** immediately before the `Do` operator, wrapped inside a `q ... Q` graphics state save/restore pair:

```pdf
q
/gs_img gs                         % /ExtGState << /Type /ExtGState /ca 0.4 >>
282.84 282.84 -173.24 173.24 85 140 cm   % Scales 400x245 + rotates 45 deg + translates
/Im2 Do                            % Paints Image XObject (which internally has /SMask 51 0 R)
Q
```

> **Crucial Excision Rule for `/Im2 Do`:**
> If you only delete the `/Im2 Do` instruction and leave `282.84 ... cm` active without a surrounding `Q`, you could corrupt the coordinate system if the generator didn't wrap each tile in `q ... Q`. However:
> * Deleting **only** `/Im2 Do` is **100% state-safe** in PDF! Why? Because `Do` only *paints* the XObject using the current state—it does not push/pop the `q`/`Q` stack, and if `cm` was inside `q ... Q`, the `Q` right after it cleanly restores the matrix anyway!
> * Afterwards, running garbage collection removes the unreferenced `/Im2` stream and its `/SMask` (`51 0 R`), shrinking the PDF file size significantly.

---

## 3. Detection Heuristics (Preventing False Positives)

Because we are now targeting **visible** semi-transparent elements ($\alpha = 0.30$ and $\alpha = 0.40$), we cannot delete every semi-transparent image or text blindly (a document might contain a legitimate company header logo or a chart with $40\%$ opacity).

Use a **Composite Watermark Confidence Ruleset**:

### 3.1 Text Watermark Classifier (`is_tiled_text_watermark`)
Flag a `BT ... ET` block if **ALL** of the following hold:
1. **Transparency:** Effective fill opacity $\text{ca} \le 0.65$ (catches both $0\%$ Huntington and $30\%$ Visions) OR `Tr == 3`.
2. **Geometric Signature OR Tiling Frequency:**
   * Rotation angle $|\theta| \in [15^\circ, 75^\circ]$ (e.g., $45^\circ$ diagonal), **OR**
   * Exact/normalized text payload repeats $\ge 3$ times on the same page, **OR** repeats across $\ge 50\%$ of pages in the document, **OR** matches user regex (`Submitted to|Ref \d+`).

### 3.2 Image XObject Watermark Classifier (`is_tiled_image_watermark`)
Pre-scan `/Resources/XObject` on each page and count invocations per XObject name (e.g., `/Im2`). Flag an Image XObject as a watermark if:
1. **Object Type:** `/Subtype == /Image`.
2. **Repetition (Tiling):** Invoked via `Do` $\ge 2$ times on a single page (Visions invokes `/Im2` **16 times per page** in a $4 \times 4$ grid) **OR** appears at the exact same diagonal angle across $\ge 3$ pages.
3. **Transparency Signature (at least one):**
   * Image dictionary contains `/SMask` or `/Mask` (pixel-level alpha), **OR**
   * Active graphics state at `Do` invocation has `/ca < 1.0` (e.g., `/ca 0.4`).

---

## 4. Drop-In Python Implementation (`pikepdf`)

Below is a clean, production-ready module designed to plug directly into your existing v1.0 engine. It handles **both** zero-opacity watermarks (v1.0) and dual-layer semi-transparent text + `/SMask` Image XObject watermarks (v2.0).

### 4.1 Prerequisites
```bash
pip install pikepdf pypdfium2 numpy
```

### 4.2 Core Engine Module (`watermark_engine_v2.py`)

```python
from __future__ import annotations
import math
import re
from dataclasses import dataclass, field
from collections import Counter
from typing import Dict, List, Optional, Set, Tuple
import pikepdf


@dataclass
class GraphicsState:
    ca: float = 1.0          # Non-stroking (fill / image) alpha
    CA: float = 1.0          # Stroking alpha
    Tr: int = 0              # Text rendering mode (3 = invisible)
    ctm: Tuple[float, float, float, float, float, float] = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    font_name: Optional[str] = None
    font_size: float = 0.0

    def clone(self) -> "GraphicsState":
        return GraphicsState(
            ca=self.ca, CA=self.CA, Tr=self.Tr,
            ctm=self.ctm, font_name=self.font_name, font_size=self.font_size
        )


@dataclass
class SanitizationConfig:
    max_text_alpha: float = 0.65            # Covers 0% (Huntington) & 30% (Visions)
    max_image_alpha: float = 0.85           # Covers 40% (Visions)
    min_image_tiles_per_page: int = 2       # Visions has 16 per page (4x4)
    min_text_tiles_per_page: int = 2        # Visions has 9 per page (3x3)
    diagonal_angle_range: Tuple[float, float] = (15.0, 75.0)
    target_text_regex: Optional[str] = None # e.g. r"Submitted to|Ref\s+\d+"
    remove_text_watermarks: bool = True
    remove_image_watermarks: bool = True
    prune_orphaned_resources: bool = True


@dataclass
class WatermarkAuditReport:
    removed_text_blocks: int = 0
    removed_image_invocations: int = 0
    detected_text_samples: Set[str] = field(default_factory=set)
    removed_xobject_names: Set[str] = field(default_factory=set)


# --- Matrix & Geometry Helpers ---

def multiply_matrix(
    m1: Tuple[float, float, float, float, float, float],
    m2: Tuple[float, float, float, float, float, float],
) -> Tuple[float, float, float, float, float, float]:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def get_rotation_degrees(m: Tuple[float, float, float, float, float, float]) -> float:
    a, b, _, _, _, _ = m
    angle = abs(math.degrees(math.atan2(b, a))) % 180.0
    return min(angle, 180.0 - angle)  # Normalize e.g. 135 deg -> 45 deg


def is_diagonal(angle_deg: float, bounds: Tuple[float, float]) -> bool:
    return bounds[0] <= angle_deg <= bounds[1]


# --- Resource Inspection Helpers ---

def parse_ext_gstates(resources: pikepdf.Dictionary) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    """Maps '/gs2' -> (ca, CA) from page /Resources/ExtGState."""
    gs_map: Dict[str, Tuple[Optional[float], Optional[float]]] = {}
    if "/ExtGState" not in resources:
        return gs_map

    for gs_name, gs_dict in resources["/ExtGState"].items():
        ca = float(gs_dict["/ca"]) if "/ca" in gs_dict else None
        CA = float(gs_dict["/CA"]) if "/CA" in gs_dict else None
        gs_map[str(gs_name)] = (ca, CA)
    return gs_map


def inspect_image_xobjects(resources: pikepdf.Dictionary) -> Dict[str, dict]:
    """Metadata for all /Subtype /Image XObjects on the page."""
    img_meta: Dict[str, dict] = {}
    if "/XObject" not in resources:
        return img_meta

    for xobj_name, xobj in resources["/XObject"].items():
        if not isinstance(xobj, pikepdf.Stream):
            continue
        subtype = str(xobj.get("/Subtype", ""))
        if subtype == "/Image":
            has_smask = "/SMask" in xobj or "/Mask" in xobj
            width = int(xobj.get("/Width", 0))
            height = int(xobj.get("/Height", 0))
            img_meta[str(xobj_name)] = {
                "has_smask": has_smask,
                "width": width,
                "height": height,
            }
    return img_meta


def extract_raw_text_from_bt_block(bt_instructions: list) -> str:
    """Extracts readable string content from Tj, TJ, ', \" inside a BT...ET block."""
    chunks: List[str] = []
    for operands, op in bt_instructions:
        op_str = str(op)
        if op_str in ("Tj", "'") and operands:
            chunks.append(_decode_pdf_string(operands[0]))
        elif op_str == '"' and len(operands) >= 3:
            chunks.append(_decode_pdf_string(operands[2]))
        elif op_str == "TJ" and operands:
            arr = operands[0]
            sub = "".join(_decode_pdf_string(item) for item in arr if isinstance(item, pikepdf.String))
            chunks.append(sub)
    return " ".join(c for c in chunks if c).strip()


def _decode_pdf_string(val) -> str:
    if isinstance(val, pikepdf.String):
        raw = bytes(val)
        try:
            return raw.decode("utf-16-be") if raw.startswith(b"\xfe\xff") else raw.decode("latin-1")
        except Exception:
            return raw.decode("latin-1", errors="ignore")
    return ""


# --- Two-Pass Page Inspector & Sanitizer ---

def process_page_dual_watermark(
    page: pikepdf.Page,
    config: SanitizationConfig,
    report: WatermarkAuditReport,
    dry_run: bool = False,
) -> None:
    resources = page.obj.get("/Resources", pikepdf.Dictionary())
    gs_map = parse_ext_gstates(resources)
    img_xobjects = inspect_image_xobjects(resources)
    instructions = list(pikepdf.parse_content_stream(page))

    # =========================================================================
    # PASS 1: Frequency & Tiling Pre-Analysis on Current Page
    # Counts how many times each Image XObject and Text String appears on page
    # =========================================================================
    do_counter: Counter[str] = Counter()
    text_counter: Counter[str] = Counter()

    idx = 0
    while idx < len(instructions):
        operands, op = instructions[idx]
        op_str = str(op)
        if op_str == "Do" and operands:
            do_counter[str(operands[0])] += 1
        elif op_str == "BT":
            end_idx = idx
            while end_idx < len(instructions) and str(instructions[end_idx][1]) != "ET":
                end_idx += 1
            txt = extract_raw_text_from_bt_block(instructions[idx : end_idx + 1])
            if txt:
                text_counter[txt] += 1
            idx = end_idx
        idx += 1

    # =========================================================================
    # PASS 2: Stateful Simulation & Surgical Stream Rewriting
    # =========================================================================
    state_stack: List[GraphicsState] = []
    state = GraphicsState()
    cleaned_instructions = []
    removed_xobjs_on_page: Set[str] = set()

    i = 0
    while i < len(instructions):
        operands, op = instructions[i]
        op_str = str(op)

        # 1. Graphics State Stack Management
        if op_str == "q":
            state_stack.append(state.clone())
            cleaned_instructions.append((operands, op))

        elif op_str == "Q":
            if state_stack:
                state = state_stack.pop()
            cleaned_instructions.append((operands, op))

        elif op_str == "gs" and operands:
            gs_name = str(operands[0])
            if gs_name in gs_map:
                ca_val, CA_val = gs_map[gs_name]
                if ca_val is not None:
                    state.ca = ca_val
                if CA_val is not None:
                    state.CA = CA_val
            cleaned_instructions.append((operands, op))

        elif op_str == "cm" and len(operands) == 6:
            mat = tuple(float(x) for x in operands)
            state.ctm = multiply_matrix(mat, state.ctm)
            cleaned_instructions.append((operands, op))

        elif op_str == "Tr" and operands:
            state.Tr = int(operands[0])
            cleaned_instructions.append((operands, op))

        # 2. Layer B Handler: Tiled /SMask + Semi-Transparent Image XObjects (/Im2 Do)
        elif op_str == "Do" and operands and config.remove_image_watermarks:
            xobj_name = str(operands[0])
            if xobj_name in img_xobjects:
                meta = img_xobjects[xobj_name]
                tile_count = do_counter[xobj_name]
                rot_angle = get_rotation_degrees(state.ctm)

                has_transparency = meta["has_smask"] or (state.ca <= config.max_image_alpha)
                is_tiled_or_rotated = (
                    tile_count >= config.min_image_tiles_per_page
                    or is_diagonal(rot_angle, config.diagonal_angle_range)
                )

                if has_transparency and is_tiled_or_rotated:
                    report.removed_image_invocations += 1
                    report.removed_xobject_names.add(xobj_name)
                    removed_xobjs_on_page.add(xobj_name)
                    # State-safe excision: skip ONLY 'Do'; surrounding q/cm/Q stays valid
                    i += 1
                    continue

            cleaned_instructions.append((operands, op))

        # 3. Layer A Handler: Zero-Opacity & Semi-Transparent Tiled Text (BT ... ET)
        elif op_str == "BT" and config.remove_text_watermarks:
            end_idx = i
            tm_matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
            local_tr = state.Tr

            while end_idx < len(instructions):
                sub_ops, sub_op = instructions[end_idx]
                sub_op_str = str(sub_op)
                if sub_op_str == "Tm" and len(sub_ops) == 6:
                    tm_matrix = tuple(float(x) for x in sub_ops)
                elif sub_op_str == "Tr" and sub_ops:
                    local_tr = int(sub_ops[0])
                elif sub_op_str == "ET":
                    break
                end_idx += 1

            bt_block = instructions[i : end_idx + 1]
            extracted_text = extract_raw_text_from_bt_block(bt_block)
            effective_matrix = multiply_matrix(tm_matrix, state.ctm)
            rot_angle = get_rotation_degrees(effective_matrix)

            is_transparent_text = (state.ca <= config.max_text_alpha) or (local_tr == 3)
            is_zero_opacity = (state.ca <= 0.02) or (local_tr == 3)

            regex_match = bool(
                config.target_text_regex
                and extracted_text
                and re.search(config.target_text_regex, extracted_text, re.IGNORECASE)
            )
            tiled_or_diagonal = (
                is_diagonal(rot_angle, config.diagonal_angle_range)
                or text_counter.get(extracted_text, 0) >= config.min_text_tiles_per_page
            )

            # OCR Safety Guard: Horizontal (0 deg) non-repeating invisible text on scanned pages is kept
            should_remove = is_transparent_text and (tiled_or_diagonal or regex_match)
            if is_zero_opacity and rot_angle < 2.0 and text_counter.get(extracted_text, 0) < 2 and not regex_match:
                should_remove = False

            if should_remove:
                report.removed_text_blocks += 1
                if extracted_text:
                    report.detected_text_samples.add(extracted_text)
                i = end_idx + 1
                continue

            cleaned_instructions.extend(bt_block)
            i = end_idx + 1
            continue

        else:
            cleaned_instructions.append((operands, op))

        i += 1

    # Commit modified stream and prune orphaned Image XObjects if not a dry run
    if not dry_run:
        page.Contents = pikepdf.Stream(page.obj.pdf, pikepdf.unparse_content_stream(cleaned_instructions))

        if config.prune_orphaned_resources and removed_xobjs_on_page and "/XObject" in resources:
            # Verify no remaining Do instruction still references the XObject on this page
            remaining_dos = {
                str(ops[0]) for ops, op in cleaned_instructions if str(op) == "Do" and ops
            }
            for xobj_name in removed_xobjs_on_page:
                if xobj_name not in remaining_dos and xobj_name in resources["/XObject"]:
                    del resources["/XObject"][xobj_name]


def sanitize_pdf_document(
    input_pdf_path: str,
    output_pdf_path: str,
    config: Optional[SanitizationConfig] = None,
) -> WatermarkAuditReport:
    cfg = config or SanitizationConfig()
    report = WatermarkAuditReport()

    with pikepdf.open(input_pdf_path) as pdf:
        for page in pdf.pages:
            process_page_dual_watermark(page, cfg, report, dry_run=False)

        # Remove unreferenced objects (including orphaned /SMask streams like 51 0 R!)
        pdf.remove_unreferenced_resources()
        pdf.save(
            output_pdf_path,
            compress_streams=True,
            object_stream_mode=pikepdf.ObjectStreamMode.generate,
        )

    return report
```

---

## 5. Handling Nested Form XObjects (Edge-Case Hardening)

Some PDF watermarking tools (like `pdfcpu` or Adobe Acrobat batch stamping) wrap all 9 text placements or all 16 `/Im2 Do` calls inside a single **Form XObject** (`/Subtype /Form`, e.g., `/FmWatermark Do`) so the page stream only has one `Do` call.

Add recursive Form XObject traversal to your `process_page_dual_watermark` pipeline:

1. When scanning `resources["/XObject"]`, check if `xobj.get("/Subtype") == "/Form"`.
2. A `/Form` XObject has its own content stream **and** its own `/Resources` dictionary!
3. Pass that Form XObject into the exact same `pikepdf.parse_content_stream(xobj)` function recursively (inheriting the parent's `state.ca` and `state.ctm` at the moment of invocation).
4. If removing the watermarks inside `/FmWatermark` leaves its stream empty (only `q`, `Q`, `gs`, `cm` with zero drawing operators), delete `/FmWatermark Do` from the parent page as well.

---

## 6. Updating the Visual Verification Gate (v1.0 $\rightarrow$ v2.0)

In v1.0, because `/ca 0` watermarks were invisible, we verified safety by asserting pixel-exact $\text{MSE} == 0.0$ across the entire page before and after sanitization.

In v2.0, **both** Layer A ($30\%$ opacity gray text) and Layer B ($40\%$ opacity logo) are visibly rendered on the original page! Removing them *intentionally* changes page pixels inside the watermark bounding regions.

### How to Implement the v2.0 Masked Verification Gate:
1. Generate a **Watermark-Only Mask**: Create an in-memory clone of the original PDF where **only** the excised watermark instructions (`BT...ET` and `/Im2 Do`) are kept on a blank white page, and render it to a grayscale bitmap $M_{\text{wm}}$ via `pypdfium2`.
2. Threshold and dilate $M_{\text{wm}}$ by $3\text{ px}$ to capture anti-aliasing fringes: `safe_zone_mask = (M_wm == 255)` (pixels where no watermark existed).
3. Render $I_{\text{orig}}$ (original PDF) and $I_{\text{clean}}$ (sanitized PDF) at $150\text{ DPI}$.
4. Compute Masked MSE strictly over `safe_zone_mask`:

$$\text{MSE}_{\text{safe}} = \frac{1}{|\Omega_{\text{safe}}|} \sum_{(x,y) \in \Omega_{\text{safe}}} \left\| I_{\text{orig}}(x,y) - I_{\text{clean}}(x,y) \right\|^2$$

* **Pass Criterion:** $\text{MSE}_{\text{safe}} == 0.0$. Every underlying bank statement number, table border, and paragraph outside the watermark footprints is mathematically guaranteed untouched, while inside the footprints where statement text overlapped the $30\%$ / $40\%$ watermark, the statement text is cleanly restored to $100\%$ contrast because PDF vectors are redrawn without the translucent overlay!

---

## 7. Quick Integration Checklist for Your Codebase

- [ ] **Step 1: Upgrade Config Schema (`Pydantic` / CLI flags):** Add `max_text_alpha` (default `0.65`), `max_image_alpha` (default `0.85`), `remove_image_watermarks: bool = True`, and `min_image_tiles_per_page: int = 2`.
- [ ] **Step 2: Add `/XObject` Inspector:** Add `inspect_image_xobjects()` alongside your existing `parse_ext_gstates()` function to detect `/Subtype /Image` and `/SMask` references.
- [ ] **Step 3: Two-Pass Per-Page Execution:** Run the fast counter pass (`do_counter` & `text_counter`) before your stateful rewriter pass so you immediately know `/Im2` appears $16\times$ and the text block appears $9\times$.
- [ ] **Step 4: Orphan Garbage Collection:** Call `pdf.remove_unreferenced_resources()` before `pdf.save(...)` so both `/Im2` (`400x245` RGB buffer) and its `/SMask` (`51 0 R` grayscale alpha buffer) are completely purged from disk.
- [ ] **Step 5: UI Preview Toggle:** Add checkboxes in your frontend allowing users to toggle removal of **Layer A (Recipient Text)** and **Layer B (Tiled Image XObjects)** independently or together.