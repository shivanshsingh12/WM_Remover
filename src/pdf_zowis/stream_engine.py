"""Stateful PDF content stream & recursive Form XObject AST inspector, X-Ray, mask, and sanitizer."""

from __future__ import annotations

import copy
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import pikepdf

from pdf_zowis.classifier import (
    PageContextStats,
    is_candidate_invisible,
    is_diagonal_angle,
    matches_image_sanitize_rules,
    matches_sanitize_rules,
)
from pdf_zowis.cmap import FontDecoderCache, decode_text_operands
from pdf_zowis.models import (
    ImageBlockCandidate,
    ResidualCleanupReport,
    SanitizeOptions,
    TextBlockCandidate,
)
from pdf_zowis.preflight import MAX_RECURSION_DEPTH, safe_read_stream_bytes
from pdf_zowis.residual_cleaner import clean_instructions_dse, purge_unused_page_resources
from pdf_zowis.state import (
    IDENTITY_MATRIX,
    ExtGStateInfo,
    GraphicsState,
    GraphicsStateStack,
    color_to_hex,
    extract_rotation_and_scale,
    matrix_from_operands,
    multiply_matrices,
    parse_ext_gstates,
)

_VISIBLE_PAINT_OPS = {
    "S",
    "s",
    "f",
    "F",
    "f*",
    "B",
    "B*",
    "b",
    "b*",
    "sh",
}

_STATE_AND_COLOR_OPS_TO_STRIP_IN_XRAY = {
    "gs",
    "g",
    "G",
    "rg",
    "RG",
    "k",
    "K",
    "cs",
    "CS",
    "sc",
    "scn",
    "SC",
    "SCN",
}

XRAY_GS_NAME = "/ZowisXrayGs"
MASK_GS_NAME = "/ZowisMaskGs"


@dataclass
class ParsedInstruction:
    """Wrapper preserving original pikepdf instruction (regular or inline image)."""

    raw: Any
    op: str
    operands: list[Any]


def _parse_stream_instructions(stream_owner: Any) -> list[ParsedInstruction]:
    """Safely decompress (if applicable) and tokenize a page or Form XObject content stream."""
    if isinstance(stream_owner, pikepdf.Stream):
        safe_read_stream_bytes(stream_owner)
    elif hasattr(stream_owner, "obj"):
        contents = stream_owner.obj.get("/Contents")
        if isinstance(contents, pikepdf.Stream):
            safe_read_stream_bytes(contents)
        elif isinstance(contents, pikepdf.Array):
            for part in contents:
                if isinstance(part, pikepdf.Stream):
                    safe_read_stream_bytes(part)

    raw_instructions = pikepdf.parse_content_stream(stream_owner)
    parsed: list[ParsedInstruction] = []
    for inst in raw_instructions:
        if hasattr(inst, "operator"):
            parsed.append(
                ParsedInstruction(
                    raw=inst,
                    op=str(inst.operator),
                    operands=list(inst.operands),
                )
            )
        else:
            parsed.append(ParsedInstruction(raw=inst, op="__INLINE_IMAGE__", operands=[]))
    return parsed


def _make_inst(op: str, operands: list[Any] | None = None) -> pikepdf.ContentStreamInstruction:
    return pikepdf.ContentStreamInstruction(operands or [], pikepdf.Operator(op))


def _ensure_ext_gstate(resources: pikepdf.Dictionary, name: str, alpha: float) -> None:
    ext_gs = resources.get("/ExtGState")
    if not isinstance(ext_gs, pikepdf.Dictionary):
        ext_gs = pikepdf.Dictionary()
        resources["/ExtGState"] = ext_gs
    if name not in ext_gs:
        ext_gs[name] = pikepdf.Dictionary(
            Type=pikepdf.Name("/ExtGState"),
            ca=alpha,
            CA=alpha,
            BM=pikepdf.Name("/Normal"),
        )


def _count_do_invocations(instructions: list[ParsedInstruction]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for inst in instructions:
        if inst.op == "Do" and inst.operands:
            key = str(inst.operands[0])
            if not key.startswith("/"):
                key = f"/{key}"
            counts[key] += 1
    return counts


def _evaluate_bt_block(
    bt_instructions: list[ParsedInstruction],
    entry_state: GraphicsState,
    ext_gstates: dict[str, ExtGStateInfo],
    resources: pikepdf.Dictionary | None,
    font_cache: FontDecoderCache,
    page_num: int,
    block_index: int,
    source_type: str,
    xobject_name: str | None,
) -> tuple[TextBlockCandidate | None, GraphicsState]:
    """Simulate text & graphics state through a BT...ET block and extract candidate metadata."""
    sim = GraphicsStateStack(entry_state)
    tm = IDENTITY_MATRIX
    tlm = IDENTITY_MATRIX

    decoded_parts: list[str] = []
    need_space_before_next = False
    rep_state: GraphicsState | None = None
    rep_tm: tuple[float, float, float, float, float, float] | None = None

    for inst in bt_instructions:
        op = inst.op
        operands = inst.operands

        if op in ("BT", "ET"):
            continue
        elif op == "Tm" and len(operands) >= 6:
            tm = matrix_from_operands(operands)
            tlm = tm
            if decoded_parts:
                need_space_before_next = True
        elif op == "Td" and len(operands) >= 2:
            tx, ty = float(operands[0]), float(operands[1])
            tlm = multiply_matrices((1.0, 0.0, 0.0, 1.0, tx, ty), tlm)
            tm = tlm
            if decoded_parts and (abs(ty) > 0.5 or abs(tx) > 1.0):
                need_space_before_next = True
        elif op == "TD" and len(operands) >= 2:
            tx, ty = float(operands[0]), float(operands[1])
            sim.current.text_leading = -ty
            tlm = multiply_matrices((1.0, 0.0, 0.0, 1.0, tx, ty), tlm)
            tm = tlm
            if decoded_parts:
                need_space_before_next = True
        elif op == "T*":
            tlm = multiply_matrices((1.0, 0.0, 0.0, 1.0, 0.0, -sim.current.text_leading), tlm)
            tm = tlm
            if decoded_parts:
                need_space_before_next = True
        elif op in ("Tj", "TJ", "'", '"'):
            if op in ("'", '"'):
                tlm = multiply_matrices((1.0, 0.0, 0.0, 1.0, 0.0, -sim.current.text_leading), tlm)
                tm = tlm
                if decoded_parts:
                    need_space_before_next = True
            decoder = font_cache.get_decoder(sim.current.font_id, resources)
            chunk = decode_text_operands(op, operands, decoder)
            if chunk:
                if need_space_before_next and decoded_parts and not decoded_parts[-1].endswith(" "):
                    decoded_parts.append(" ")
                decoded_parts.append(chunk)
                need_space_before_next = False
            if rep_state is None:
                rep_state = sim.current.clone()
                rep_tm = tm
        else:
            sim.apply_operator(op, operands, ext_gstates, resources)

    exit_state = sim.current
    if rep_state is None or rep_tm is None:
        return None, exit_state

    decoded_text = "".join(decoded_parts).strip()
    m_eff = multiply_matrices(rep_tm, rep_state.ctm)
    rotation_deg, scale, tx, ty = extract_rotation_and_scale(m_eff)
    eff_font_size = round(scale * rep_state.font_size, 2)

    if rep_state.tr == 1:
        color_cs = rep_state.stroke_cs
        color_hex = color_to_hex(rep_state.stroke_cs, rep_state.stroke_color)
    else:
        color_cs = rep_state.fill_cs
        color_hex = color_to_hex(rep_state.fill_cs, rep_state.fill_color)

    cand = TextBlockCandidate(
        page=page_num,
        block_index=block_index,
        source_type="form_xobject" if source_type == "form_xobject" else "page",
        xobject_name=xobject_name,
        ext_gstate_id=rep_state.ext_gstate_id,
        fill_opacity_ca=round(rep_state.ca, 6),
        stroke_opacity_CA=round(rep_state.CA, 6),
        has_transparent_smask=rep_state.has_transparent_smask,
        text_render_mode_Tr=rep_state.tr,
        font_id=rep_state.font_id,
        font_size_pt=eff_font_size,
        color_space=color_cs,
        color_hex=color_hex,
        rotation_deg=rotation_deg,
        effective_scale=round(scale, 4),
        tx=round(tx, 2),
        ty=round(ty, 2),
        decoded_text=decoded_text,
    )
    return cand, exit_state


@dataclass
class StreamInspectionResult:
    candidates: list[TextBlockCandidate] = field(default_factory=list)
    image_candidates: list[ImageBlockCandidate] = field(default_factory=list)
    page_stats: dict[int, PageContextStats] = field(default_factory=dict)


def inspect_pdf_streams(
    pdf: pikepdf.Pdf,
    alpha_threshold: float = 0.65,
    max_image_alpha: float = 0.85,
    min_image_tiles_per_page: int = 2,
    diagonal_angle_min: float = 15.0,
    diagonal_angle_max: float = 75.0,
) -> StreamInspectionResult:
    """Inspect all pages and nested Form XObjects for Layer A text & Layer B image watermarks."""
    result = StreamInspectionResult()
    font_cache = FontDecoderCache()
    raw_image_observations: list[ImageBlockCandidate] = []

    for page_num, page in enumerate(pdf.pages, start=1):
        pstat = PageContextStats(page=page_num)
        result.page_stats[page_num] = pstat
        resources = page.obj.get("/Resources")
        if not isinstance(resources, pikepdf.Dictionary):
            resources = None

        instructions = _parse_stream_instructions(page)
        stack = GraphicsStateStack()
        block_counter = [0]
        op_counter = [0]

        _inspect_instruction_seq(
            instructions=instructions,
            resources=resources,
            stack=stack,
            font_cache=font_cache,
            page_num=page_num,
            pstat=pstat,
            alpha_threshold=alpha_threshold,
            max_image_alpha=max_image_alpha,
            block_counter=block_counter,
            op_counter=op_counter,
            out_candidates=result.candidates,
            out_image_observations=raw_image_observations,
            source_type="page",
            parent_xobject_name=None,
            depth=0,
            visited_xobjects=set(),
        )

    # Filter image observations with v2.0 Composite Image Watermark Classifier:
    # Transparency (/SMask or /Mask or ca <= max_image_alpha) AND
    # (Tiled >= min_image_tiles_per_page on page OR diagonal across >= 3 pages / diagonal on page)
    diag_pages_by_xobj: dict[str, set[int]] = {}
    for img in raw_image_observations:
        if is_diagonal_angle(img.rotation_deg, diagonal_angle_min, diagonal_angle_max):
            diag_pages_by_xobj.setdefault(img.xobject_name, set()).add(img.page)

    for img in raw_image_observations:
        has_transparency = img.has_smask or (img.fill_opacity_ca <= max_image_alpha)
        is_diag = is_diagonal_angle(img.rotation_deg, diagonal_angle_min, diagonal_angle_max)
        is_tiled = img.instances_on_page >= min_image_tiles_per_page
        cross_page_diag = len(diag_pages_by_xobj.get(img.xobject_name, set())) >= 3

        if has_transparency and (is_tiled or is_diag or cross_page_diag):
            if img.has_smask:
                img.flag_reasons.append("image_has_smask")
            if img.fill_opacity_ca <= max_image_alpha:
                img.flag_reasons.append(f"image_alpha_ca={img.fill_opacity_ca}")
            if is_tiled:
                img.flag_reasons.append(f"tiled_x{img.instances_on_page}_on_page")
            if is_diag:
                img.flag_reasons.append(f"diagonal_{img.rotation_deg:.1f}deg")
            result.image_candidates.append(img)

    return result


def _inspect_instruction_seq(
    instructions: list[ParsedInstruction],
    resources: pikepdf.Dictionary | None,
    stack: GraphicsStateStack,
    font_cache: FontDecoderCache,
    page_num: int,
    pstat: PageContextStats,
    alpha_threshold: float,
    max_image_alpha: float,
    block_counter: list[int],
    op_counter: list[int],
    out_candidates: list[TextBlockCandidate],
    out_image_observations: list[ImageBlockCandidate],
    source_type: str,
    parent_xobject_name: str | None,
    depth: int,
    visited_xobjects: set[tuple[int, int]],
) -> None:
    ext_gstates = parse_ext_gstates(resources)
    do_counts = _count_do_invocations(instructions)
    i = 0
    n = len(instructions)

    while i < n:
        inst = instructions[i]
        op = inst.op
        operands = inst.operands

        if op == "BT":
            end_idx = i + 1
            while end_idx < n and instructions[end_idx].op != "ET":
                end_idx += 1
            bt_slice = instructions[i : min(end_idx + 1, n)]
            b_idx = block_counter[0]
            block_counter[0] += 1

            cand, exit_state = _evaluate_bt_block(
                bt_instructions=bt_slice,
                entry_state=stack.current,
                ext_gstates=ext_gstates,
                resources=resources,
                font_cache=font_cache,
                page_num=page_num,
                block_index=b_idx,
                source_type=source_type,
                xobject_name=parent_xobject_name,
            )
            stack.current = exit_state

            if cand is not None:
                if is_candidate_invisible(cand, alpha_threshold):
                    pstat.invisible_text_blocks += 1
                    out_candidates.append(cand)
                elif cand.decoded_text:
                    pstat.visible_text_blocks += 1

            i = end_idx + 1
            continue

        if op == "Do" and operands and isinstance(resources, pikepdf.Dictionary):
            xobj_key = str(operands[0])
            if not xobj_key.startswith("/"):
                xobj_key = f"/{xobj_key}"
            xobjects = resources.get("/XObject")
            if isinstance(xobjects, pikepdf.Dictionary) and xobj_key in xobjects:
                target = xobjects[xobj_key]
                if isinstance(target, pikepdf.Stream):
                    subtype = str(target.get("/Subtype", ""))
                    if subtype == "/Image":
                        cur_op_idx = op_counter[0]
                        op_counter[0] += 1
                        w = int(target.get("/Width", 0) or 0)
                        h = int(target.get("/Height", 0) or 0)
                        has_smask = "/SMask" in target or "/Mask" in target
                        rot_deg, _scale, _tx, _ty = extract_rotation_and_scale(stack.current.ctm)
                        tile_count = do_counts.get(xobj_key, 1)

                        # Track large non-tiled opaque image for OCR page detection
                        if w >= 250 and h >= 250 and tile_count == 1 and not has_smask and stack.current.ca > max_image_alpha:
                            pstat.has_large_image_xobject = True

                        out_image_observations.append(
                            ImageBlockCandidate(
                                page=page_num,
                                op_index=cur_op_idx,
                                source_type="form_xobject" if source_type == "form_xobject" else "page",
                                parent_xobject_name=parent_xobject_name,
                                xobject_name=xobj_key,
                                ext_gstate_id=stack.current.ext_gstate_id,
                                fill_opacity_ca=round(stack.current.ca, 6),
                                has_smask=has_smask,
                                width=w,
                                height=h,
                                rotation_deg=rot_deg,
                                instances_on_page=tile_count,
                            )
                        )
                    elif subtype == "/Form" and depth < MAX_RECURSION_DEPTH:
                        objgen = (int(target.objgen[0]), int(target.objgen[1]))
                        if objgen == (0, 0) or objgen not in visited_xobjects:
                            next_visited = set(visited_xobjects)
                            if objgen != (0, 0):
                                next_visited.add(objgen)

                            child_stack = GraphicsStateStack(stack.current)
                            form_matrix_obj = target.get("/Matrix")
                            if isinstance(form_matrix_obj, pikepdf.Array) and len(form_matrix_obj) >= 6:
                                child_stack.current.ctm = multiply_matrices(
                                    matrix_from_operands(list(form_matrix_obj)),
                                    child_stack.current.ctm,
                                )
                            form_res = target.get("/Resources")
                            effective_res = (
                                form_res if isinstance(form_res, pikepdf.Dictionary) else resources
                            )
                            form_insts = _parse_stream_instructions(target)
                            _inspect_instruction_seq(
                                instructions=form_insts,
                                resources=effective_res,
                                stack=child_stack,
                                font_cache=font_cache,
                                page_num=page_num,
                                pstat=pstat,
                                alpha_threshold=alpha_threshold,
                                max_image_alpha=max_image_alpha,
                                block_counter=block_counter,
                                op_counter=op_counter,
                                out_candidates=out_candidates,
                                out_image_observations=out_image_observations,
                                source_type="form_xobject",
                                parent_xobject_name=xobj_key,
                                depth=depth + 1,
                                visited_xobjects=next_visited,
                            )
            i += 1
            continue

        if op == "__INLINE_IMAGE__":
            pstat.has_large_image_xobject = True
        else:
            stack.apply_operator(op, operands, ext_gstates, resources)
        i += 1


def _rewrite_bt_xray(bt_slice: list[ParsedInstruction]) -> list[pikepdf.ContentStreamInstruction]:
    """Wrap a flagged BT...ET block in high-visibility crimson (#FF0055, ca=0.75, 0 Tr)."""
    out: list[pikepdf.ContentStreamInstruction] = [
        _make_inst("q"),
        _make_inst("gs", [pikepdf.Name(XRAY_GS_NAME)]),
        _make_inst("rg", [1.0, 0.0, 0.3333]),
        _make_inst("RG", [1.0, 0.0, 0.3333]),
        _make_inst("Tr", [0]),
    ]
    for inst in bt_slice:
        if inst.op in _STATE_AND_COLOR_OPS_TO_STRIP_IN_XRAY or inst.op == "Tr":
            continue
        out.append(inst.raw)
    out.append(_make_inst("Q"))
    return out


def _overlay_image_xray(do_inst: Any) -> list[pikepdf.ContentStreamInstruction]:
    """Keep image Do and overlay a #FF0055 crimson bounding box + X-cross on the [0,0,1,1] unit square."""
    return [
        do_inst,
        _make_inst("q"),
        _make_inst("gs", [pikepdf.Name(XRAY_GS_NAME)]),
        _make_inst("RG", [1.0, 0.0, 0.3333]),
        _make_inst("w", [0.02]),
        _make_inst("re", [0, 0, 1, 1]),
        _make_inst("S"),
        _make_inst("m", [0, 0]),
        _make_inst("l", [1, 1]),
        _make_inst("S"),
        _make_inst("m", [0, 1]),
        _make_inst("l", [1, 0]),
        _make_inst("S"),
        _make_inst("Q"),
    ]


def apply_xray_to_pdf(
    pdf: pikepdf.Pdf,
    flagged_blocks_by_page: dict[int, set[int]],
    flagged_images_by_page: dict[int, set[int]] | None = None,
) -> None:
    """Mutate an in-memory cloned PDF so all flagged text & image watermarks show crimson (#FF0055)."""
    font_cache = FontDecoderCache()
    img_map = flagged_images_by_page or {}

    for page_num, page in enumerate(pdf.pages, start=1):
        target_blocks = flagged_blocks_by_page.get(page_num, set())
        target_images = img_map.get(page_num, set())
        if not target_blocks and not target_images:
            continue

        resources = page.obj.get("/Resources")
        if not isinstance(resources, pikepdf.Dictionary):
            resources = pikepdf.Dictionary()
            page.obj["/Resources"] = resources
        _ensure_ext_gstate(resources, XRAY_GS_NAME, 0.75)

        instructions = _parse_stream_instructions(page)
        stack = GraphicsStateStack()
        block_counter = [0]
        op_counter = [0]

        rewritten = _rewrite_seq_xray(
            pdf=pdf,
            instructions=instructions,
            resources=resources,
            stack=stack,
            font_cache=font_cache,
            page_num=page_num,
            block_counter=block_counter,
            op_counter=op_counter,
            target_blocks=target_blocks,
            target_images=target_images,
            source_type="page",
            xobject_name=None,
            depth=0,
            visited_xobjects=set(),
        )
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(rewritten))


def _rewrite_seq_xray(
    pdf: pikepdf.Pdf,
    instructions: list[ParsedInstruction],
    resources: pikepdf.Dictionary,
    stack: GraphicsStateStack,
    font_cache: FontDecoderCache,
    page_num: int,
    block_counter: list[int],
    op_counter: list[int],
    target_blocks: set[int],
    target_images: set[int],
    source_type: str,
    xobject_name: str | None,
    depth: int,
    visited_xobjects: set[tuple[int, int]],
) -> list[Any]:
    ext_gstates = parse_ext_gstates(resources)
    out: list[Any] = []
    i = 0
    n = len(instructions)

    while i < n:
        inst = instructions[i]
        op = inst.op
        operands = inst.operands

        if op == "BT":
            end_idx = i + 1
            while end_idx < n and instructions[end_idx].op != "ET":
                end_idx += 1
            bt_slice = instructions[i : min(end_idx + 1, n)]
            b_idx = block_counter[0]
            block_counter[0] += 1

            _cand, exit_state = _evaluate_bt_block(
                bt_instructions=bt_slice,
                entry_state=stack.current,
                ext_gstates=ext_gstates,
                resources=resources,
                font_cache=font_cache,
                page_num=page_num,
                block_index=b_idx,
                source_type=source_type,
                xobject_name=xobject_name,
            )
            stack.current = exit_state

            if b_idx in target_blocks:
                out.extend(_rewrite_bt_xray(bt_slice))
            else:
                out.extend(x.raw for x in bt_slice)
            i = end_idx + 1
            continue

        if op == "Do" and operands:
            xobj_key = str(operands[0])
            if not xobj_key.startswith("/"):
                xobj_key = f"/{xobj_key}"
            xobjects = resources.get("/XObject")
            if isinstance(xobjects, pikepdf.Dictionary) and xobj_key in xobjects:
                target = xobjects[xobj_key]
                if isinstance(target, pikepdf.Stream):
                    subtype = str(target.get("/Subtype", ""))
                    if subtype == "/Image":
                        cur_op_idx = op_counter[0]
                        op_counter[0] += 1
                        if cur_op_idx in target_images:
                            out.extend(_overlay_image_xray(inst.raw))
                        else:
                            out.append(inst.raw)
                        i += 1
                        continue
                    if subtype == "/Form" and depth < MAX_RECURSION_DEPTH:
                        objgen = (int(target.objgen[0]), int(target.objgen[1]))
                        if objgen == (0, 0) or objgen not in visited_xobjects:
                            next_visited = set(visited_xobjects)
                            if objgen != (0, 0):
                                next_visited.add(objgen)

                            child_stack = GraphicsStateStack(stack.current)
                            form_matrix_obj = target.get("/Matrix")
                            if isinstance(form_matrix_obj, pikepdf.Array) and len(form_matrix_obj) >= 6:
                                child_stack.current.ctm = multiply_matrices(
                                    matrix_from_operands(list(form_matrix_obj)),
                                    child_stack.current.ctm,
                                )

                            cloned_form = copy.copy(target)
                            form_res = cloned_form.get("/Resources")
                            if not isinstance(form_res, pikepdf.Dictionary):
                                form_res = pikepdf.Dictionary()
                                cloned_form["/Resources"] = form_res
                            else:
                                form_res = copy.copy(form_res)
                                cloned_form["/Resources"] = form_res
                            _ensure_ext_gstate(form_res, XRAY_GS_NAME, 0.75)

                            form_insts = _parse_stream_instructions(target)
                            rewritten_form = _rewrite_seq_xray(
                                pdf=pdf,
                                instructions=form_insts,
                                resources=form_res if form_res.get("/Font") else resources,
                                stack=child_stack,
                                font_cache=font_cache,
                                page_num=page_num,
                                block_counter=block_counter,
                                op_counter=op_counter,
                                target_blocks=target_blocks,
                                target_images=target_images,
                                source_type="form_xobject",
                                xobject_name=xobj_key,
                                depth=depth + 1,
                                visited_xobjects=next_visited,
                            )
                            cloned_form.write(pikepdf.unparse_content_stream(rewritten_form))
                            new_key = _unique_resource_name(xobjects, f"{xobj_key}_xray")
                            xobjects[new_key] = pdf.make_indirect(cloned_form)
                            out.append(_make_inst("Do", [pikepdf.Name(new_key)]))
                            i += 1
                            continue

            out.append(inst.raw)
            i += 1
            continue

        if op != "__INLINE_IMAGE__":
            stack.apply_operator(op, operands, ext_gstates, resources)
        out.append(inst.raw)
        i += 1

    return out


def build_watermark_mask_pdf(
    pdf: pikepdf.Pdf,
    removed_blocks_by_page: dict[int, set[int]],
    removed_images_by_page: dict[int, set[int]],
) -> None:
    """Mutate an in-memory cloned PDF to keep ONLY removed watermarks on a blank white page."""
    font_cache = FontDecoderCache()

    for page_num, page in enumerate(pdf.pages, start=1):
        target_blocks = removed_blocks_by_page.get(page_num, set())
        target_images = removed_images_by_page.get(page_num, set())
        if not target_blocks and not target_images:
            page.Contents = pdf.make_stream(b"")
            continue

        resources = page.obj.get("/Resources")
        if not isinstance(resources, pikepdf.Dictionary):
            resources = pikepdf.Dictionary()
            page.obj["/Resources"] = resources
        _ensure_ext_gstate(resources, MASK_GS_NAME, 1.0)

        instructions = _parse_stream_instructions(page)
        stack = GraphicsStateStack()
        block_counter = [0]
        op_counter = [0]

        mask_insts = _rewrite_seq_mask(
            pdf=pdf,
            instructions=instructions,
            resources=resources,
            stack=stack,
            font_cache=font_cache,
            page_num=page_num,
            block_counter=block_counter,
            op_counter=op_counter,
            target_blocks=target_blocks,
            target_images=target_images,
            source_type="page",
            xobject_name=None,
            depth=0,
            visited_xobjects=set(),
        )
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(mask_insts))


def _rewrite_bt_mask(bt_slice: list[ParsedInstruction]) -> list[pikepdf.ContentStreamInstruction]:
    """Render removed text block in opaque black so its footprint is captured in the mask."""
    out: list[pikepdf.ContentStreamInstruction] = [
        _make_inst("q"),
        _make_inst("gs", [pikepdf.Name(MASK_GS_NAME)]),
        _make_inst("rg", [0.0, 0.0, 0.0]),
        _make_inst("RG", [0.0, 0.0, 0.0]),
        _make_inst("Tr", [0]),
    ]
    for inst in bt_slice:
        if inst.op in _STATE_AND_COLOR_OPS_TO_STRIP_IN_XRAY or inst.op == "Tr":
            continue
        out.append(inst.raw)
    out.append(_make_inst("Q"))
    return out


def _rewrite_seq_mask(
    pdf: pikepdf.Pdf,
    instructions: list[ParsedInstruction],
    resources: pikepdf.Dictionary,
    stack: GraphicsStateStack,
    font_cache: FontDecoderCache,
    page_num: int,
    block_counter: list[int],
    op_counter: list[int],
    target_blocks: set[int],
    target_images: set[int],
    source_type: str,
    xobject_name: str | None,
    depth: int,
    visited_xobjects: set[tuple[int, int]],
) -> list[Any]:
    ext_gstates = parse_ext_gstates(resources)
    out: list[Any] = []
    i = 0
    n = len(instructions)

    while i < n:
        inst = instructions[i]
        op = inst.op
        operands = inst.operands

        if op == "BT":
            end_idx = i + 1
            while end_idx < n and instructions[end_idx].op != "ET":
                end_idx += 1
            bt_slice = instructions[i : min(end_idx + 1, n)]
            b_idx = block_counter[0]
            block_counter[0] += 1

            _cand, exit_state = _evaluate_bt_block(
                bt_instructions=bt_slice,
                entry_state=stack.current,
                ext_gstates=ext_gstates,
                resources=resources,
                font_cache=font_cache,
                page_num=page_num,
                block_index=b_idx,
                source_type=source_type,
                xobject_name=xobject_name,
            )
            stack.current = exit_state

            if b_idx in target_blocks:
                out.extend(_rewrite_bt_mask(bt_slice))
            i = end_idx + 1
            continue

        if op == "Do" and operands:
            xobj_key = str(operands[0])
            if not xobj_key.startswith("/"):
                xobj_key = f"/{xobj_key}"
            xobjects = resources.get("/XObject")
            if isinstance(xobjects, pikepdf.Dictionary) and xobj_key in xobjects:
                target = xobjects[xobj_key]
                if isinstance(target, pikepdf.Stream):
                    subtype = str(target.get("/Subtype", ""))
                    if subtype == "/Image":
                        cur_op_idx = op_counter[0]
                        op_counter[0] += 1
                        if cur_op_idx in target_images:
                            # Paint solid black footprint over the [0,0,1,1] image unit square
                            out.append(_make_inst("q"))
                            out.append(_make_inst("gs", [pikepdf.Name(MASK_GS_NAME)]))
                            out.append(_make_inst("rg", [0.0, 0.0, 0.0]))
                            out.append(_make_inst("re", [0, 0, 1, 1]))
                            out.append(_make_inst("f"))
                            out.append(_make_inst("Q"))
                        i += 1
                        continue
                    if subtype == "/Form" and depth < MAX_RECURSION_DEPTH:
                        objgen = (int(target.objgen[0]), int(target.objgen[1]))
                        if objgen == (0, 0) or objgen not in visited_xobjects:
                            next_visited = set(visited_xobjects)
                            if objgen != (0, 0):
                                next_visited.add(objgen)

                            child_stack = GraphicsStateStack(stack.current)
                            form_matrix_obj = target.get("/Matrix")
                            if isinstance(form_matrix_obj, pikepdf.Array) and len(form_matrix_obj) >= 6:
                                child_stack.current.ctm = multiply_matrices(
                                    matrix_from_operands(list(form_matrix_obj)),
                                    child_stack.current.ctm,
                                )

                            cloned_form = copy.copy(target)
                            form_res = cloned_form.get("/Resources")
                            if not isinstance(form_res, pikepdf.Dictionary):
                                form_res = pikepdf.Dictionary()
                                cloned_form["/Resources"] = form_res
                            else:
                                form_res = copy.copy(form_res)
                                cloned_form["/Resources"] = form_res
                            _ensure_ext_gstate(form_res, MASK_GS_NAME, 1.0)

                            form_insts = _parse_stream_instructions(target)
                            rewritten_form = _rewrite_seq_mask(
                                pdf=pdf,
                                instructions=form_insts,
                                resources=form_res if form_res.get("/Font") else resources,
                                stack=child_stack,
                                font_cache=font_cache,
                                page_num=page_num,
                                block_counter=block_counter,
                                op_counter=op_counter,
                                target_blocks=target_blocks,
                                target_images=target_images,
                                source_type="form_xobject",
                                xobject_name=xobj_key,
                                depth=depth + 1,
                                visited_xobjects=next_visited,
                            )
                            cloned_form.write(pikepdf.unparse_content_stream(rewritten_form))
                            new_key = _unique_resource_name(xobjects, f"{xobj_key}_mask")
                            xobjects[new_key] = pdf.make_indirect(cloned_form)
                            out.append(_make_inst("Do", [pikepdf.Name(new_key)]))
                            i += 1
                            continue
            i += 1
            continue

        if op == "__INLINE_IMAGE__":
            i += 1
            continue

        stack.apply_operator(op, operands, ext_gstates, resources)
        if op in _VISIBLE_PAINT_OPS:
            # Suppress non-watermark path painting in mask PDF
            out.append(_make_inst("n"))
        else:
            out.append(inst.raw)
        i += 1

    return out


def _unique_resource_name(resource_dict: pikepdf.Dictionary, prefix: str) -> str:
    clean_prefix = prefix if prefix.startswith("/") else f"/{prefix}"
    candidate = clean_prefix
    idx = 1
    while candidate in resource_dict:
        candidate = f"{clean_prefix}_{idx}"
        idx += 1
    return candidate


@dataclass
class SanitizationStats:
    removed_text_blocks: int = 0
    removed_image_invocations: int = 0
    removed_image_xobjects: set[str] = field(default_factory=set)
    removed_form_xobject_invocations: int = 0
    sanitized_form_xobjects: int = 0
    pruned_ext_gstates: int = 0
    pruned_fonts: int = 0
    pruned_xobjects: int = 0
    modified_pages: set[int] = field(default_factory=set)
    removed_blocks_by_page: dict[int, set[int]] = field(default_factory=dict)
    removed_images_by_page: dict[int, set[int]] = field(default_factory=dict)
    residual_cleanup: ResidualCleanupReport = field(default_factory=ResidualCleanupReport)


@dataclass
class _ScopeFrame:
    out: list[Any]
    has_kept_paint: bool = False
    had_removal: bool = False


def sanitize_pdf_streams(
    pdf: pikepdf.Pdf,
    candidates: list[TextBlockCandidate],
    image_candidates: list[ImageBlockCandidate],
    options: SanitizeOptions,
) -> SanitizationStats:
    """State-safely excise targeted Layer A text blocks & Layer B Image XObject Do calls."""
    stats = SanitizationStats()
    candidate_map: dict[tuple[int, int], TextBlockCandidate] = {
        (c.page, c.block_index): c for c in candidates
    }
    image_map: dict[tuple[int, int], ImageBlockCandidate] = {
        (img.page, img.op_index): img for img in image_candidates
    }
    font_cache = FontDecoderCache()

    for page_num, page in enumerate(pdf.pages, start=1):
        if options.page_range is not None and page_num not in options.page_range:
            continue

        resources = page.obj.get("/Resources")
        if not isinstance(resources, pikepdf.Dictionary):
            resources = None

        instructions = _parse_stream_instructions(page)
        stack = GraphicsStateStack()
        block_counter = [0]
        op_counter = [0]

        rewritten, changed, _has_visible = _sanitize_seq(
            pdf=pdf,
            instructions=instructions,
            resources=resources,
            stack=stack,
            font_cache=font_cache,
            page_num=page_num,
            candidate_map=candidate_map,
            image_map=image_map,
            options=options,
            block_counter=block_counter,
            op_counter=op_counter,
            stats=stats,
            source_type="page",
            parent_xobject_name=None,
            depth=0,
            visited_xobjects=set(),
        )

        if changed:
            if options.cleanup_residual_states:
                rewritten, _dse_changed = clean_instructions_dse(rewritten, stats.residual_cleanup)
            page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(rewritten))
            stats.modified_pages.add(page_num)
            stats.residual_cleanup.pages_processed += 1

            if options.prune_orphan_resources and isinstance(resources, pikepdf.Dictionary):
                purge_unused_page_resources(page, rewritten, stats.residual_cleanup, page_num)
                stats.pruned_ext_gstates = len(stats.residual_cleanup.purged_extgstates)
                stats.pruned_fonts = len(stats.residual_cleanup.purged_fonts)
                stats.pruned_xobjects = len(stats.residual_cleanup.purged_xobjects)

    return stats


def _sanitize_seq(
    pdf: pikepdf.Pdf,
    instructions: list[ParsedInstruction],
    resources: pikepdf.Dictionary | None,
    stack: GraphicsStateStack,
    font_cache: FontDecoderCache,
    page_num: int,
    candidate_map: dict[tuple[int, int], TextBlockCandidate],
    image_map: dict[tuple[int, int], ImageBlockCandidate],
    options: SanitizeOptions,
    block_counter: list[int],
    op_counter: list[int],
    stats: SanitizationStats,
    source_type: str,
    parent_xobject_name: str | None,
    depth: int,
    visited_xobjects: set[tuple[int, int]],
) -> tuple[list[Any], bool, bool]:
    """Return (rewritten_instructions, changed, has_kept_visible_content)."""
    ext_gstates = parse_ext_gstates(resources)
    root_frame = _ScopeFrame(out=[])
    frames: list[_ScopeFrame] = [root_frame]
    changed = False

    i = 0
    n = len(instructions)

    while i < n:
        inst = instructions[i]
        op = inst.op
        operands = inst.operands

        if op == "q":
            stack.push()
            frames.append(_ScopeFrame(out=[inst.raw], has_kept_paint=False))
            i += 1
            continue

        if op == "Q":
            stack.pop()
            if len(frames) > 1:
                finished = frames.pop()
                parent = frames[-1]
                if finished.has_kept_paint or not finished.had_removal:
                    parent.out.extend(finished.out)
                    parent.out.append(inst.raw)
                    if finished.has_kept_paint:
                        parent.has_kept_paint = True
                    if finished.had_removal:
                        parent.had_removal = True
                else:
                    parent.had_removal = True
            else:
                frames[-1].out.append(inst.raw)
            i += 1
            continue

        if op == "BT":
            end_idx = i + 1
            while end_idx < n and instructions[end_idx].op != "ET":
                end_idx += 1
            bt_slice = instructions[i : min(end_idx + 1, n)]
            b_idx = block_counter[0]
            block_counter[0] += 1

            _cand, exit_state = _evaluate_bt_block(
                bt_instructions=bt_slice,
                entry_state=stack.current,
                ext_gstates=ext_gstates,
                resources=resources,
                font_cache=font_cache,
                page_num=page_num,
                block_index=b_idx,
                source_type=source_type,
                xobject_name=parent_xobject_name,
            )
            stack.current = exit_state

            cand = candidate_map.get((page_num, b_idx))
            if cand is not None and matches_sanitize_rules(cand, options):
                stats.removed_text_blocks += 1
                stats.removed_blocks_by_page.setdefault(page_num, set()).add(b_idx)
                frames[-1].had_removal = True
                changed = True
                i = end_idx + 1
                continue

            frames[-1].out.extend(x.raw for x in bt_slice)
            frames[-1].has_kept_paint = True
            i = end_idx + 1
            continue

        if op == "Do" and operands and isinstance(resources, pikepdf.Dictionary):
            xobj_key = str(operands[0])
            if not xobj_key.startswith("/"):
                xobj_key = f"/{xobj_key}"
            xobjects = resources.get("/XObject")
            if isinstance(xobjects, pikepdf.Dictionary) and xobj_key in xobjects:
                target = xobjects[xobj_key]
                if isinstance(target, pikepdf.Stream):
                    subtype = str(target.get("/Subtype", ""))
                    if subtype == "/Image":
                        cur_op_idx = op_counter[0]
                        op_counter[0] += 1
                        img_cand = image_map.get((page_num, cur_op_idx))
                        if img_cand is not None and matches_image_sanitize_rules(img_cand, options):
                            stats.removed_image_invocations += 1
                            stats.removed_image_xobjects.add(xobj_key)
                            stats.removed_images_by_page.setdefault(page_num, set()).add(cur_op_idx)
                            frames[-1].had_removal = True
                            changed = True
                            i += 1
                            continue

                        frames[-1].out.append(inst.raw)
                        frames[-1].has_kept_paint = True
                        i += 1
                        continue
                    if subtype == "/Form" and depth < MAX_RECURSION_DEPTH:
                        objgen = (int(target.objgen[0]), int(target.objgen[1]))
                        if objgen == (0, 0) or objgen not in visited_xobjects:
                            next_visited = set(visited_xobjects)
                            if objgen != (0, 0):
                                next_visited.add(objgen)

                            child_stack = GraphicsStateStack(stack.current)
                            form_matrix_obj = target.get("/Matrix")
                            if isinstance(form_matrix_obj, pikepdf.Array) and len(form_matrix_obj) >= 6:
                                child_stack.current.ctm = multiply_matrices(
                                    matrix_from_operands(list(form_matrix_obj)),
                                    child_stack.current.ctm,
                                )

                            form_res = target.get("/Resources")
                            effective_res = (
                                form_res if isinstance(form_res, pikepdf.Dictionary) else resources
                            )
                            form_insts = _parse_stream_instructions(target)
                            rewritten_form, form_changed, form_has_visible = _sanitize_seq(
                                pdf=pdf,
                                instructions=form_insts,
                                resources=effective_res,
                                stack=child_stack,
                                font_cache=font_cache,
                                page_num=page_num,
                                candidate_map=candidate_map,
                                image_map=image_map,
                                options=options,
                                block_counter=block_counter,
                                op_counter=op_counter,
                                stats=stats,
                                source_type="form_xobject",
                                parent_xobject_name=xobj_key,
                                depth=depth + 1,
                                visited_xobjects=next_visited,
                            )

                            if form_changed:
                                changed = True
                                frames[-1].had_removal = True
                                if not form_has_visible:
                                    stats.removed_form_xobject_invocations += 1
                                    i += 1
                                    continue
                                else:
                                    cloned = copy.copy(target)
                                    cloned.write(pikepdf.unparse_content_stream(rewritten_form))
                                    new_key = _unique_resource_name(xobjects, f"{xobj_key}_clean")
                                    xobjects[new_key] = pdf.make_indirect(cloned)
                                    frames[-1].out.append(_make_inst("Do", [pikepdf.Name(new_key)]))
                                    frames[-1].has_kept_paint = True
                                    stats.sanitized_form_xobjects += 1
                                    i += 1
                                    continue
                            else:
                                frames[-1].out.append(inst.raw)
                                frames[-1].has_kept_paint = True
                                i += 1
                                continue

            frames[-1].out.append(inst.raw)
            frames[-1].has_kept_paint = True
            i += 1
            continue

        if op == "__INLINE_IMAGE__":
            frames[-1].out.append(inst.raw)
            frames[-1].has_kept_paint = True
            i += 1
            continue

        if op in _VISIBLE_PAINT_OPS:
            if stack.current.ca > 0.02 or stack.current.CA > 0.02:
                frames[-1].has_kept_paint = True
        stack.apply_operator(op, operands, ext_gstates, resources)
        frames[-1].out.append(inst.raw)
        i += 1

    while len(frames) > 1:
        top = frames.pop()
        frames[-1].out.extend(top.out)
        if top.has_kept_paint:
            frames[-1].has_kept_paint = True

    return root_frame.out, changed, root_frame.has_kept_paint


def _prune_orphans_on_resources(
    resources: pikepdf.Dictionary,
    rewritten_instructions: list[Any],
    stats: SanitizationStats,
) -> None:
    """Remove unreferenced /ExtGState, /Font, and /XObject entries on a sanitized page."""
    used_gs: set[str] = set()
    used_fonts: set[str] = set()
    used_xobjs: set[str] = set()

    for raw in rewritten_instructions:
        if not hasattr(raw, "operator"):
            continue
        op = str(raw.operator)
        ops = list(raw.operands)
        if op == "gs" and ops:
            used_gs.add(str(ops[0]))
        elif op == "Tf" and ops:
            used_fonts.add(str(ops[0]))
        elif op == "Do" and ops:
            used_xobjs.add(str(ops[0]))

    xobjects_dict = resources.get("/XObject")
    if isinstance(xobjects_dict, pikepdf.Dictionary):
        for k, v in list(xobjects_dict.items()):
            k_str = str(k)
            if k_str in used_xobjs and isinstance(v, pikepdf.Stream) and str(v.get("/Subtype", "")) == "/Form":
                try:
                    for raw in pikepdf.parse_content_stream(v):
                        if not hasattr(raw, "operator"):
                            continue
                        op = str(raw.operator)
                        ops = list(raw.operands)
                        if op == "gs" and ops:
                            used_gs.add(str(ops[0]))
                        elif op == "Tf" and ops:
                            used_fonts.add(str(ops[0]))
                        elif op == "Do" and ops:
                            used_xobjs.add(str(ops[0]))
                except Exception:
                    pass

    ext_gs = resources.get("/ExtGState")
    if isinstance(ext_gs, pikepdf.Dictionary):
        for k in list(ext_gs.keys()):
            if str(k) not in used_gs:
                del ext_gs[k]
                stats.pruned_ext_gstates += 1

    fonts = resources.get("/Font")
    if isinstance(fonts, pikepdf.Dictionary):
        for k in list(fonts.keys()):
            if str(k) not in used_fonts:
                del fonts[k]
                stats.pruned_fonts += 1

    if isinstance(xobjects_dict, pikepdf.Dictionary):
        for k in list(xobjects_dict.keys()):
            if str(k) not in used_xobjs:
                del xobjects_dict[k]
                stats.pruned_xobjects += 1
