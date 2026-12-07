"""FR-5.4 & v2.0: 150 DPI strict MSE==0.0 and Masked Safe-Zone MSE_safe==0.0 verification."""

from __future__ import annotations

import numpy as np
import pypdfium2 as pdfium

from pdf_zowis.models import PageVerificationResult, VerificationResult


def _box_blur_2d(arr: np.ndarray, ksize: int = 11) -> np.ndarray:
    """Fast separable 2D box filter using cumulative sums in pure NumPy."""
    pad = ksize // 2
    padded = np.pad(arr, ((pad, pad), (pad, pad)), mode="edge")
    cs = np.cumsum(padded, axis=0)
    cs = np.vstack([np.zeros((1, padded.shape[1]), dtype=arr.dtype), cs])
    horiz = (cs[ksize:, :] - cs[:-ksize, :]) / ksize

    cs2 = np.cumsum(horiz, axis=1)
    cs2 = np.hstack([np.zeros((horiz.shape[0], 1), dtype=arr.dtype), cs2])
    return (cs2[:, ksize:] - cs2[:, :-ksize]) / ksize


def _dilate_mask(mask: np.ndarray, radius: int = 3) -> np.ndarray:
    """Binary morphological dilation by `radius` pixels in pure NumPy."""
    if radius <= 0 or not np.any(mask):
        return mask
    h, w = mask.shape
    padded = np.pad(mask, ((radius, radius), (radius, radius)), mode="constant", constant_values=False)
    out = np.zeros_like(mask, dtype=bool)
    for dy in range(0, 2 * radius + 1):
        for dx in range(0, 2 * radius + 1):
            out |= padded[dy : dy + h, dx : dx + w]
    return out


def compute_mse_and_ssim(img1: np.ndarray, img2: np.ndarray) -> tuple[float, float]:
    """Compute pixel-wise MSE and luminance-averaged SSIM between two uint8 RGB images."""
    if img1.shape != img2.shape:
        return float("inf"), 0.0

    if np.array_equal(img1, img2):
        return 0.0, 1.0

    a = img1.astype(np.float64)
    b = img2.astype(np.float64)
    mse = float(np.mean((a - b) ** 2))

    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    ssim_vals: list[float] = []

    for ch in range(a.shape[2] if a.ndim == 3 else 1):
        x = a[:, :, ch] if a.ndim == 3 else a
        y = b[:, :, ch] if b.ndim == 3 else b

        if x.shape[0] < 11 or x.shape[1] < 11:
            mu_x = float(np.mean(x))
            mu_y = float(np.mean(y))
            var_x = float(np.var(x))
            var_y = float(np.var(y))
            cov_xy = float(np.mean((x - mu_x) * (y - mu_y)))
            num = (2 * mu_x * mu_y + c1) * (2 * cov_xy + c2)
            den = (mu_x ** 2 + mu_y ** 2 + c1) * (var_x + var_y + c2)
            ssim_vals.append(num / den if den != 0 else 1.0)
            continue

        mu_x = _box_blur_2d(x)
        mu_y = _box_blur_2d(y)
        mu_x2 = mu_x * mu_x
        mu_y2 = mu_y * mu_y
        mu_xy = mu_x * mu_y

        sigma_x2 = np.maximum(0.0, _box_blur_2d(x * x) - mu_x2)
        sigma_y2 = np.maximum(0.0, _box_blur_2d(y * y) - mu_y2)
        sigma_xy = _box_blur_2d(x * y) - mu_xy

        num = (2.0 * mu_xy + c1) * (2.0 * sigma_xy + c2)
        den = (mu_x2 + mu_y2 + c1) * (sigma_x2 + sigma_y2 + c2)
        ssim_map = np.where(den != 0.0, num / den, 1.0)
        ssim_vals.append(float(np.mean(ssim_map)))

    return mse, float(np.mean(ssim_vals))


def verify_visual_equivalence(
    original_pdf_bytes: bytes,
    sanitized_pdf_bytes: bytes,
    pages_to_check: list[int],
    dpi: int = 150,
    password: str | None = None,
) -> VerificationResult:
    """Strict v1.0 gate: render each modified page at `dpi` and verify global MSE == 0.0."""
    if not pages_to_check:
        return VerificationResult(
            executed=True, mode="strict", dpi=dpi, all_passed=True, max_mse=0.0, min_ssim=1.0
        )

    scale = dpi / 72.0
    doc_orig = pdfium.PdfDocument(original_pdf_bytes, password=password)
    doc_clean = pdfium.PdfDocument(sanitized_pdf_bytes, password=password)

    try:
        if len(doc_orig) != len(doc_clean):
            return VerificationResult(
                executed=True,
                mode="strict",
                dpi=dpi,
                all_passed=False,
                max_mse=float("inf"),
                min_ssim=0.0,
                error_message="Page count mismatch between original and sanitized PDF.",
            )

        page_results: list[PageVerificationResult] = []
        max_mse = 0.0
        min_ssim = 1.0
        all_passed = True

        for page_num in sorted(set(pages_to_check)):
            idx = page_num - 1
            if idx < 0 or idx >= len(doc_orig):
                continue

            bmp_orig = doc_orig[idx].render(scale=scale)
            bmp_clean = doc_clean[idx].render(scale=scale)
            try:
                arr_orig = bmp_orig.to_numpy()
                arr_clean = bmp_clean.to_numpy()
            finally:
                bmp_orig.close()
                bmp_clean.close()

            mse, ssim = compute_mse_and_ssim(arr_orig, arr_clean)
            passed = mse == 0.0
            if not passed:
                all_passed = False
            if mse > max_mse:
                max_mse = mse
            if ssim < min_ssim:
                min_ssim = ssim

            page_results.append(
                PageVerificationResult(
                    page=page_num,
                    mse=round(mse, 8) if np.isfinite(mse) else 1e9,
                    global_mse=round(mse, 8) if np.isfinite(mse) else 1e9,
                    ssim=round(ssim, 6),
                    safe_zone_coverage_pct=100.0,
                    passed=passed,
                )
            )

        return VerificationResult(
            executed=True,
            mode="strict",
            dpi=dpi,
            all_passed=all_passed,
            max_mse=round(max_mse, 8) if np.isfinite(max_mse) else 1e9,
            max_global_mse=round(max_mse, 8) if np.isfinite(max_mse) else 1e9,
            min_ssim=round(min_ssim, 6),
            page_results=page_results,
            error_message=None if all_passed else f"Visual MSE={max_mse:.6f} > 0 detected.",
        )
    finally:
        doc_orig.close()
        doc_clean.close()


def verify_masked_equivalence(
    original_pdf_bytes: bytes,
    sanitized_pdf_bytes: bytes,
    mask_pdf_bytes: bytes,
    pages_to_check: list[int],
    dpi: int = 150,
    password: str | None = None,
    dilation_px: int = 3,
) -> VerificationResult:
    """v2.0 Masked Gate: verify MSE_safe == 0.0 strictly outside removed watermark footprints."""
    if not pages_to_check:
        return VerificationResult(
            executed=True, mode="masked", dpi=dpi, all_passed=True, max_mse=0.0, min_ssim=1.0
        )

    scale = dpi / 72.0
    doc_orig = pdfium.PdfDocument(original_pdf_bytes, password=password)
    doc_clean = pdfium.PdfDocument(sanitized_pdf_bytes, password=password)
    doc_mask = pdfium.PdfDocument(mask_pdf_bytes, password=password)

    try:
        if len(doc_orig) != len(doc_clean) or len(doc_orig) != len(doc_mask):
            return VerificationResult(
                executed=True,
                mode="masked",
                dpi=dpi,
                all_passed=False,
                max_mse=float("inf"),
                min_ssim=0.0,
                error_message="Page count mismatch during masked visual verification.",
            )

        page_results: list[PageVerificationResult] = []
        max_safe_mse = 0.0
        max_global_mse = 0.0
        min_ssim = 1.0
        all_passed = True

        for page_num in sorted(set(pages_to_check)):
            idx = page_num - 1
            if idx < 0 or idx >= len(doc_orig):
                continue

            bmp_orig = doc_orig[idx].render(scale=scale)
            bmp_clean = doc_clean[idx].render(scale=scale)
            bmp_mask = doc_mask[idx].render(scale=scale)
            try:
                arr_orig = bmp_orig.to_numpy()
                arr_clean = bmp_clean.to_numpy()
                arr_mask = bmp_mask.to_numpy()
            finally:
                bmp_orig.close()
                bmp_clean.close()
                bmp_mask.close()

            if arr_orig.shape != arr_clean.shape or arr_orig.shape[:2] != arr_mask.shape[:2]:
                all_passed = False
                max_safe_mse = float("inf")
                page_results.append(
                    PageVerificationResult(
                        page=page_num,
                        mse=1e9,
                        global_mse=1e9,
                        ssim=0.0,
                        safe_zone_coverage_pct=0.0,
                        passed=False,
                    )
                )
                continue

            wm_mask = np.any(arr_mask < 250, axis=-1) if arr_mask.ndim == 3 else (arr_mask < 250)
            dilated_wm = _dilate_mask(wm_mask, radius=dilation_px)
            safe_zone = ~dilated_wm
            coverage_pct = float(np.mean(safe_zone) * 100.0)

            a = arr_orig.astype(np.float64)
            b = arr_clean.astype(np.float64)
            global_mse = float(np.mean((a - b) ** 2))

            if np.any(safe_zone):
                safe_diff = a[safe_zone] - b[safe_zone]
                safe_mse = float(np.mean(safe_diff ** 2))
            else:
                safe_mse = 0.0

            # Replace watermark footprint in orig with clean so SSIM reflects safe-zone fidelity
            orig_masked = arr_orig.copy()
            orig_masked[dilated_wm] = arr_clean[dilated_wm]
            _m, safe_ssim = compute_mse_and_ssim(orig_masked, arr_clean)

            passed = safe_mse == 0.0
            if not passed:
                all_passed = False
            if safe_mse > max_safe_mse:
                max_safe_mse = safe_mse
            if global_mse > max_global_mse:
                max_global_mse = global_mse
            if safe_ssim < min_ssim:
                min_ssim = safe_ssim

            page_results.append(
                PageVerificationResult(
                    page=page_num,
                    mse=round(safe_mse, 8),
                    global_mse=round(global_mse, 8),
                    ssim=round(safe_ssim, 6),
                    safe_zone_coverage_pct=round(coverage_pct, 2),
                    passed=passed,
                )
            )

        return VerificationResult(
            executed=True,
            mode="masked",
            dpi=dpi,
            all_passed=all_passed,
            max_mse=round(max_safe_mse, 8) if np.isfinite(max_safe_mse) else 1e9,
            max_global_mse=round(max_global_mse, 8) if np.isfinite(max_global_mse) else 1e9,
            min_ssim=round(min_ssim, 6),
            page_results=page_results,
            error_message=None
            if all_passed
            else f"Masked Safe-Zone MSE_safe={max_safe_mse:.6f} > 0 detected.",
        )
    finally:
        doc_orig.close()
        doc_clean.close()
        doc_mask.close()
