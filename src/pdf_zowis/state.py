"""PDF Graphics State Machine, affine matrix math, and ExtGState / Color helpers."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, field
from typing import Any

import pikepdf

IDENTITY_MATRIX: tuple[float, float, float, float, float, float] = (
    1.0,
    0.0,
    0.0,
    1.0,
    0.0,
    0.0,
)


def multiply_matrices(
    m1: tuple[float, float, float, float, float, float],
    m2: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float, float, float]:
    """Multiply two 2D PDF affine matrices (m1 * m2 in row-vector convention)."""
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


def matrix_from_operands(operands: list[Any]) -> tuple[float, float, float, float, float, float]:
    if len(operands) < 6:
        return IDENTITY_MATRIX
    return (
        float(operands[0]),
        float(operands[1]),
        float(operands[2]),
        float(operands[3]),
        float(operands[4]),
        float(operands[5]),
    )


def extract_rotation_and_scale(
    matrix: tuple[float, float, float, float, float, float],
) -> tuple[float, float, float, float]:
    """Return (rotation_deg, scale_factor, tx, ty) from affine matrix [a, b, c, d, e, f]."""
    a, b, _c, _d, e, f = matrix
    angle_rad = math.atan2(b, a)
    rotation_deg = math.degrees(angle_rad)
    # Normalize -180..180 with -0.0 -> 0.0
    if abs(rotation_deg) < 1e-6:
        rotation_deg = 0.0
    scale = math.hypot(a, b)
    return round(rotation_deg, 4), scale, e, f


def clamp_byte(val: float) -> int:
    return max(0, min(255, int(round(val * 255.0))))


def color_to_hex(color_space: str | None, components: list[float]) -> str:
    """Convert PDF color space + components into normalized #RRGGBB hex string."""
    if not components:
        return "#000000"

    cs = (color_space or "").lstrip("/")
    if cs == "DeviceGray" or len(components) == 1:
        g = clamp_byte(components[0])
        return f"#{g:02X}{g:02X}{g:02X}"
    if cs == "DeviceRGB" or len(components) == 3:
        r, g, b = (clamp_byte(components[0]), clamp_byte(components[1]), clamp_byte(components[2]))
        return f"#{r:02X}{g:02X}{b:02X}"
    if cs == "DeviceCMYK" or len(components) == 4:
        c, m, y, k = components[:4]
        r = clamp_byte((1.0 - c) * (1.0 - k))
        g = clamp_byte((1.0 - m) * (1.0 - k))
        b = clamp_byte((1.0 - y) * (1.0 - k))
        return f"#{r:02X}{g:02X}{b:02X}"
    return "#000000"


@dataclass
class ExtGStateInfo:
    name: str
    ca: float | None = None
    CA: float | None = None
    has_transparent_smask: bool = False


def _is_transparent_smask(smask_obj: Any) -> bool:
    """Detect whether an /SMask entry represents a transparent/zero-alpha mask."""
    if not isinstance(smask_obj, pikepdf.Dictionary):
        return False
    subtype = str(smask_obj.get("/S", ""))
    if subtype not in ("/Alpha", "/Luminosity"):
        return False
    g_stream = smask_obj.get("/G")
    if isinstance(g_stream, pikepdf.Stream):
        try:
            data = g_stream.read_bytes().strip()
            if not data:
                return True
            # Check if Form XObject only paints black (0 g / 0 0 0 rg) under Luminosity or empty
            if subtype == "/Luminosity" and (b"0 0 0 rg" in data or b"0 g" in data) and b"BT" not in data:
                return True
        except Exception:
            return False
    return False


def parse_ext_gstates(resources: pikepdf.Dictionary | None) -> dict[str, ExtGStateInfo]:
    """Parse /Resources/ExtGState dictionary into normalized ExtGStateInfo entries."""
    result: dict[str, ExtGStateInfo] = {}
    if not isinstance(resources, pikepdf.Dictionary):
        return result

    ext_gs = resources.get("/ExtGState")
    if not isinstance(ext_gs, pikepdf.Dictionary):
        return result

    for raw_key, val in ext_gs.items():
        name = str(raw_key)
        if not name.startswith("/"):
            name = f"/{name}"
        if not isinstance(val, pikepdf.Dictionary):
            continue
        ca = float(val["/ca"]) if "/ca" in val else None
        CA = float(val["/CA"]) if "/CA" in val else None
        has_smask = _is_transparent_smask(val.get("/SMask"))
        result[name] = ExtGStateInfo(name=name, ca=ca, CA=CA, has_transparent_smask=has_smask)
    return result


@dataclass
class GraphicsState:
    ca: float = 1.0
    CA: float = 1.0
    ext_gstate_id: str | None = None
    has_transparent_smask: bool = False
    tr: int = 0
    ctm: tuple[float, float, float, float, float, float] = IDENTITY_MATRIX
    font_id: str | None = None
    font_size: float = 0.0
    fill_cs: str = "/DeviceGray"
    fill_color: list[float] = field(default_factory=lambda: [0.0])
    stroke_cs: str = "/DeviceGray"
    stroke_color: list[float] = field(default_factory=lambda: [0.0])
    text_leading: float = 0.0

    def clone(self) -> GraphicsState:
        return GraphicsState(
            ca=self.ca,
            CA=self.CA,
            ext_gstate_id=self.ext_gstate_id,
            has_transparent_smask=self.has_transparent_smask,
            tr=self.tr,
            ctm=self.ctm,
            font_id=self.font_id,
            font_size=self.font_size,
            fill_cs=self.fill_cs,
            fill_color=list(self.fill_color),
            stroke_cs=self.stroke_cs,
            stroke_color=list(self.stroke_color),
            text_leading=self.text_leading,
        )


class GraphicsStateStack:
    """LIFO stack for PDF q / Q graphics state transitions."""

    def __init__(self, initial: GraphicsState | None = None) -> None:
        self.current: GraphicsState = initial.clone() if initial else GraphicsState()
        self._stack: list[GraphicsState] = []

    def push(self) -> None:
        self._stack.append(self.current.clone())

    def pop(self) -> None:
        if self._stack:
            self.current = self._stack.pop()

    def apply_ext_gstate(self, gs_info: ExtGStateInfo) -> None:
        self.current.ext_gstate_id = gs_info.name
        if gs_info.ca is not None:
            self.current.ca = gs_info.ca
        if gs_info.CA is not None:
            self.current.CA = gs_info.CA
        self.current.has_transparent_smask = gs_info.has_transparent_smask

    def apply_operator(
        self,
        op: str,
        operands: list[Any],
        ext_gstates: dict[str, ExtGStateInfo],
        resources: pikepdf.Dictionary | None = None,
    ) -> None:
        """Update graphics state for non-BT operators."""
        if op == "q":
            self.push()
        elif op == "Q":
            self.pop()
        elif op == "gs" and operands:
            gs_name = str(operands[0])
            if not gs_name.startswith("/"):
                gs_name = f"/{gs_name}"
            if gs_name in ext_gstates:
                self.apply_ext_gstate(ext_gstates[gs_name])
            else:
                self.current.ext_gstate_id = gs_name
        elif op == "cm" and len(operands) >= 6:
            m = matrix_from_operands(operands)
            self.current.ctm = multiply_matrices(m, self.current.ctm)
        elif op == "Tr" and operands:
            try:
                self.current.tr = int(operands[0])
            except (TypeError, ValueError):
                pass
        elif op == "Tf" and len(operands) >= 2:
            f_name = str(operands[0])
            if not f_name.startswith("/"):
                f_name = f"/{f_name}"
            self.current.font_id = f_name
            try:
                self.current.font_size = float(operands[1])
            except (TypeError, ValueError):
                pass
        elif op == "TL" and operands:
            try:
                self.current.text_leading = float(operands[0])
            except (TypeError, ValueError):
                pass
        elif op == "g" and operands:
            self.current.fill_cs = "/DeviceGray"
            self.current.fill_color = [float(operands[0])]
        elif op == "G" and operands:
            self.current.stroke_cs = "/DeviceGray"
            self.current.stroke_color = [float(operands[0])]
        elif op == "rg" and len(operands) >= 3:
            self.current.fill_cs = "/DeviceRGB"
            self.current.fill_color = [float(operands[0]), float(operands[1]), float(operands[2])]
        elif op == "RG" and len(operands) >= 3:
            self.current.stroke_cs = "/DeviceRGB"
            self.current.stroke_color = [float(operands[0]), float(operands[1]), float(operands[2])]
        elif op == "k" and len(operands) >= 4:
            self.current.fill_cs = "/DeviceCMYK"
            self.current.fill_color = [
                float(operands[0]),
                float(operands[1]),
                float(operands[2]),
                float(operands[3]),
            ]
        elif op == "K" and len(operands) >= 4:
            self.current.stroke_cs = "/DeviceCMYK"
            self.current.stroke_color = [
                float(operands[0]),
                float(operands[1]),
                float(operands[2]),
                float(operands[3]),
            ]
        elif op == "cs" and operands:
            self.current.fill_cs = _resolve_colorspace_name(str(operands[0]), resources)
        elif op == "CS" and operands:
            self.current.stroke_cs = _resolve_colorspace_name(str(operands[0]), resources)
        elif op in ("sc", "scn") and operands:
            nums = _numeric_operands(operands)
            if nums:
                self.current.fill_color = nums
        elif op in ("SC", "SCN") and operands:
            nums = _numeric_operands(operands)
            if nums:
                self.current.stroke_color = nums


def _numeric_operands(operands: list[Any]) -> list[float]:
    nums: list[float] = []
    for o in operands:
        try:
            nums.append(float(o))
        except (TypeError, ValueError):
            pass
    return nums


def _resolve_colorspace_name(cs_name: str, resources: pikepdf.Dictionary | None) -> str:
    if cs_name in ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK"):
        return cs_name
    if isinstance(resources, pikepdf.Dictionary):
        cs_dict = resources.get("/ColorSpace")
        if isinstance(cs_dict, pikepdf.Dictionary) and cs_name in cs_dict:
            target = cs_dict[cs_name]
            if isinstance(target, pikepdf.Array) and len(target) >= 1:
                base = str(target[0])
                if base == "/ICCBased" and len(target) >= 2 and isinstance(target[1], pikepdf.Stream):
                    n = int(target[1].get("/N", 3))
                    return {1: "/DeviceGray", 3: "/DeviceRGB", 4: "/DeviceCMYK"}.get(n, cs_name)
                return base
    return cs_name
