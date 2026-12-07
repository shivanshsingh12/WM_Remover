"""v3.0 Dead-State Elimination (DSE) & Reference-Counted /Resources Purge."""

from __future__ import annotations

from typing import Any

import pikepdf

from pdf_zowis.models import ResidualCleanupReport
from pdf_zowis.preflight import MAX_RECURSION_DEPTH

PAINT_OPERATORS: set[str] = {
    "Tj",
    "TJ",
    "'",
    '"',
    "S",
    "s",
    "f",
    "F",
    "f*",
    "B",
    "B*",
    "b",
    "b*",
    "Do",
    "BI",
    "EI",
    "sh",
    "__INLINE_IMAGE__",
}

PURE_STATE_OPERATORS: set[str] = {
    "gs",
    "Tf",
    "Tc",
    "Tw",
    "Tz",
    "TL",
    "Tr",
    "Ts",
    "Tm",
    "Td",
    "TD",
    "T*",
    "cs",
    "CS",
    "sc",
    "scn",
    "SC",
    "SCN",
    "g",
    "G",
    "rg",
    "RG",
    "k",
    "K",
    "cm",
    "w",
    "J",
    "j",
    "M",
    "d",
    "ri",
    "i",
}


def _op_name(inst: Any) -> str:
    if hasattr(inst, "operator"):
        return str(inst.operator)
    return "__INLINE_IMAGE__"


def _op_operands(inst: Any) -> list[Any]:
    if hasattr(inst, "operands"):
        return list(inst.operands)
    return []


def collapse_empty_text_blocks(instructions: list[Any]) -> tuple[list[Any], int]:
    """Pass A1: Remove BT ... ET blocks containing zero text-painting operators."""
    out: list[Any] = []
    removed_count = 0
    i = 0
    n = len(instructions)

    while i < n:
        inst = instructions[i]
        if _op_name(inst) == "BT":
            end_idx = i + 1
            has_paint = False
            while end_idx < n:
                sub_op = _op_name(instructions[end_idx])
                if sub_op in PAINT_OPERATORS:
                    has_paint = True
                if sub_op == "ET":
                    break
                end_idx += 1

            if not has_paint and end_idx < n:
                removed_count += 1
                i = end_idx + 1
                continue

        out.append(inst)
        i += 1

    return out, removed_count


def collapse_noop_qQ_scopes(instructions: list[Any]) -> tuple[list[Any], int]:
    """Pass A2: Iteratively collapse q ... Q scopes containing ONLY pure state operators."""
    current = instructions
    total_collapsed = 0

    while True:
        collapsed_in_pass = 0
        stack: list[tuple[int, bool]] = []
        out: list[Any] = []

        for inst in current:
            op_str = _op_name(inst)

            if op_str == "q":
                stack.append((len(out), False))
                out.append(inst)

            elif op_str == "Q" and stack:
                q_start_idx, has_effect = stack.pop()
                if not has_effect:
                    del out[q_start_idx:]
                    collapsed_in_pass += 1
                else:
                    out.append(inst)
                    if stack:
                        parent_idx, _ = stack[-1]
                        stack[-1] = (parent_idx, True)

            else:
                out.append(inst)
                if op_str not in PURE_STATE_OPERATORS:
                    if stack:
                        top_idx, _ = stack[-1]
                        stack[-1] = (top_idx, True)

        total_collapsed += collapsed_in_pass
        current = out
        if collapsed_in_pass == 0:
            break

    return current, total_collapsed


def prune_dead_state_tails(instructions: list[Any]) -> tuple[list[Any], int]:
    """Pass B: Remove pure state operators reaching EOF or Q with no intervening PAINT/CLIP."""
    n = len(instructions)
    keep = [True] * n
    pruned_count = 0
    effect_ahead = False

    for idx in range(n - 1, -1, -1):
        op_str = _op_name(instructions[idx])

        if op_str == "Q":
            effect_ahead = False
        elif op_str == "q":
            effect_ahead = True
        elif op_str in PURE_STATE_OPERATORS:
            if not effect_ahead:
                keep[idx] = False
                pruned_count += 1
        else:
            effect_ahead = True

    return [inst for idx, inst in enumerate(instructions) if keep[idx]], pruned_count


def purge_unused_page_resources(
    page: pikepdf.Page,
    instructions: list[Any],
    report: ResidualCleanupReport,
    page_num: int,
) -> bool:
    """Pass C: Delete unreferenced /ExtGState, /Font, /XObject keys and empty sub-dicts."""
    resources = page.obj.get("/Resources")
    if not isinstance(resources, pikepdf.Dictionary):
        return False

    used_gs: set[str] = set()
    used_fonts: set[str] = set()
    used_xobjs: set[str] = set()
    visited_forms: set[tuple[int, int]] = set()

    def collect_refs(
        inst_list: list[Any],
        res_dict: pikepdf.Dictionary | None,
        depth: int = 0,
    ) -> None:
        if depth > MAX_RECURSION_DEPTH:
            return
        for inst in inst_list:
            op_str = _op_name(inst)
            operands = _op_operands(inst)
            if op_str == "gs" and operands:
                used_gs.add(str(operands[0]))
            elif op_str == "Tf" and operands:
                used_fonts.add(str(operands[0]))
            elif op_str == "Do" and operands:
                xname = str(operands[0])
                if not xname.startswith("/"):
                    xname = f"/{xname}"
                used_xobjs.add(xname)
                if isinstance(res_dict, pikepdf.Dictionary):
                    xobjs = res_dict.get("/XObject")
                    if isinstance(xobjs, pikepdf.Dictionary) and xname in xobjs:
                        xobj = xobjs[xname]
                        if isinstance(xobj, pikepdf.Stream) and str(xobj.get("/Subtype", "")) == "/Form":
                            objgen = (int(xobj.objgen[0]), int(xobj.objgen[1]))
                            if objgen == (0, 0) or objgen not in visited_forms:
                                if objgen != (0, 0):
                                    visited_forms.add(objgen)
                                try:
                                    sub_inst = list(pikepdf.parse_content_stream(xobj))
                                    sub_res = xobj.get("/Resources")
                                    eff_res = (
                                        sub_res
                                        if isinstance(sub_res, pikepdf.Dictionary)
                                        else res_dict
                                    )
                                    collect_refs(sub_inst, eff_res, depth + 1)
                                except Exception:
                                    pass

    collect_refs(instructions, resources, 0)

    changed = False

    if "/ExtGState" in resources and isinstance(resources["/ExtGState"], pikepdf.Dictionary):
        ext_dict = resources["/ExtGState"]
        for key in list(ext_dict.keys()):
            if str(key) not in used_gs:
                del ext_dict[key]
                report.purged_extgstates.append(f"P{page_num}:{key}")
                changed = True
        if len(ext_dict) == 0:
            del resources["/ExtGState"]
            changed = True

    if "/Font" in resources and isinstance(resources["/Font"], pikepdf.Dictionary):
        font_dict = resources["/Font"]
        for key in list(font_dict.keys()):
            if str(key) not in used_fonts:
                del font_dict[key]
                report.purged_fonts.append(f"P{page_num}:{key}")
                changed = True
        if len(font_dict) == 0:
            del resources["/Font"]
            changed = True

    if "/XObject" in resources and isinstance(resources["/XObject"], pikepdf.Dictionary):
        xobj_dict = resources["/XObject"]
        for key in list(xobj_dict.keys()):
            if str(key) not in used_xobjs:
                del xobj_dict[key]
                report.purged_xobjects.append(f"P{page_num}:{key}")
                changed = True
        if len(xobj_dict) == 0:
            del resources["/XObject"]
            changed = True

    return changed


def clean_instructions_dse(
    instructions: list[Any],
    report: ResidualCleanupReport,
) -> tuple[list[Any], bool]:
    """Run Pass A1 -> Pass A2 -> Pass B on an instruction list."""
    instructions, bt_removed = collapse_empty_text_blocks(instructions)
    report.collapsed_empty_BT_blocks += bt_removed

    instructions, qq_removed = collapse_noop_qQ_scopes(instructions)
    report.collapsed_empty_qQ_scopes += qq_removed

    instructions, dead_ops_removed = prune_dead_state_tails(instructions)
    report.pruned_dead_state_ops += dead_ops_removed

    changed = (bt_removed + qq_removed + dead_ops_removed) > 0
    return instructions, changed


def clean_residual_configurations_on_page(
    pdf: pikepdf.Pdf,
    page: pikepdf.Page,
    page_num: int,
    report: ResidualCleanupReport,
) -> bool:
    """Run full v3.0 DSE + Resource Purge on a page. Returns True if page was modified."""
    instructions = list(pikepdf.parse_content_stream(page))
    cleaned_instructions, stream_changed = clean_instructions_dse(instructions, report)

    if stream_changed:
        page.Contents = pdf.make_stream(pikepdf.unparse_content_stream(cleaned_instructions))

    res_changed = purge_unused_page_resources(page, cleaned_instructions, report, page_num)
    report.pages_processed += 1
    return stream_changed or res_changed
