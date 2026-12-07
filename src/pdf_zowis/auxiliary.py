"""Module 3: Auxiliary watermark & metadata scanner and selective sanitizer."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

import pikepdf

from pdf_zowis.models import (
    AnnotationFinding,
    AuxiliaryFindings,
    MetadataFinding,
    OcgFinding,
    SanitizeOptions,
)

_TRACKING_KEYWORDS_RE = re.compile(
    r"(watermark|submitted\s+to|recipient|ref\s*#?\d+|confidential|tracking|copy\s+for|prepared\s+for)",
    re.IGNORECASE,
)


def _is_suspicious_text(text: str) -> tuple[bool, str | None]:
    if not text:
        return False, None
    m = _TRACKING_KEYWORDS_RE.search(text)
    if m:
        return True, f"matched_keyword:{m.group(1).lower()}"
    return False, None


def inspect_auxiliary(pdf: pikepdf.Pdf) -> AuxiliaryFindings:
    """Audit /Info, XMP /Metadata, /OCProperties (/OCGs), and /Annots."""
    metadata_findings: list[MetadataFinding] = []
    ocg_findings: list[OcgFinding] = []
    annot_findings: list[AnnotationFinding] = []

    # 1. Legacy Document Information Dictionary (/Info)
    docinfo = getattr(pdf, "docinfo", None)
    if isinstance(docinfo, pikepdf.Dictionary):
        for raw_k, raw_v in docinfo.items():
            key = str(raw_k)
            val = str(raw_v)
            susp, reason = _is_suspicious_text(f"{key} {val}")
            metadata_findings.append(
                MetadataFinding(source="info", key=key, value=val, suspicious=susp, reason=reason)
            )

    # 2. XMP /Metadata XML packet
    xmp_stream = pdf.Root.get("/Metadata")
    if isinstance(xmp_stream, pikepdf.Stream):
        try:
            xmp_bytes = xmp_stream.read_bytes()
            xmp_text = xmp_bytes.decode("utf-8", errors="replace")
            root = ET.fromstring(xmp_text)
            for elem in root.iter():
                tag_name = elem.tag.split("}")[-1] if "}" in elem.tag else elem.tag
                text_val = (elem.text or "").strip()
                if text_val:
                    susp, reason = _is_suspicious_text(f"{tag_name} {text_val}")
                    metadata_findings.append(
                        MetadataFinding(
                            source="xmp",
                            key=tag_name,
                            value=text_val,
                            suspicious=susp,
                            reason=reason,
                        )
                    )
        except Exception:
            susp, reason = _is_suspicious_text(str(xmp_stream))
            metadata_findings.append(
                MetadataFinding(
                    source="xmp",
                    key="raw_xmp",
                    value="(unparsed XMP stream)",
                    suspicious=susp,
                    reason=reason,
                )
            )

    # 3. Optional Content Groups (/OCProperties / /OCGs)
    oc_props = pdf.Root.get("/OCProperties")
    if isinstance(oc_props, pikepdf.Dictionary):
        default_cfg = oc_props.get("/D")
        off_refs: set[tuple[int, int]] = set()
        on_refs: set[tuple[int, int]] = set()
        if isinstance(default_cfg, pikepdf.Dictionary):
            for arr_key, target_set in (("/OFF", off_refs), ("/ON", on_refs)):
                arr = default_cfg.get(arr_key)
                if isinstance(arr, pikepdf.Array):
                    for item in arr:
                        if hasattr(item, "objgen"):
                            target_set.add((int(item.objgen[0]), int(item.objgen[1])))

        ocgs = oc_props.get("/OCGs")
        if isinstance(ocgs, pikepdf.Array):
            for ocg in ocgs:
                if not isinstance(ocg, pikepdf.Dictionary):
                    continue
                name = str(ocg.get("/Name", "Unnamed_OCG"))
                obj_ref = f"{ocg.objgen[0]} {ocg.objgen[1]} R"
                obj_key = (int(ocg.objgen[0]), int(ocg.objgen[1]))
                default_state = "OFF" if obj_key in off_refs else ("ON" if obj_key in on_refs else None)

                usage = ocg.get("/Usage")
                print_state = None
                view_state = None
                if isinstance(usage, pikepdf.Dictionary):
                    pr = usage.get("/Print")
                    if isinstance(pr, pikepdf.Dictionary) and "/PrintState" in pr:
                        print_state = str(pr["/PrintState"]).lstrip("/")
                    vw = usage.get("/View")
                    if isinstance(vw, pikepdf.Dictionary) and "/ViewState" in vw:
                        view_state = str(vw["/ViewState"]).lstrip("/")

                susp = False
                reasons: list[str] = []
                kw_susp, kw_reason = _is_suspicious_text(name)
                if kw_susp and kw_reason:
                    susp = True
                    reasons.append(kw_reason)
                if (default_state == "OFF" or view_state == "OFF") and print_state == "ON":
                    susp = True
                    reasons.append("hidden_on_screen_print_on")
                elif default_state == "OFF" or view_state == "OFF":
                    susp = True
                    reasons.append("hidden_ocg_layer")

                ocg_findings.append(
                    OcgFinding(
                        name=name,
                        object_ref=obj_ref,
                        default_state=default_state,
                        print_state=print_state,
                        view_state=view_state,
                        suspicious=susp,
                        reason=",".join(reasons) if reasons else None,
                    )
                )

    # 4. Page /Annots (/Watermark, /Stamp, /FreeText with zero opacity /CA 0)
    for page_idx, page in enumerate(pdf.pages, start=1):
        annots = page.obj.get("/Annots")
        if not isinstance(annots, pikepdf.Array):
            continue
        for annot in annots:
            if not isinstance(annot, pikepdf.Dictionary):
                continue
            subtype = str(annot.get("/Subtype", ""))
            if subtype not in ("/Watermark", "/Stamp", "/FreeText"):
                continue
            ca_val = float(annot["/CA"]) if "/CA" in annot else None
            contents = str(annot.get("/Contents", ""))
            rect_obj = annot.get("/Rect")
            rect = [float(x) for x in rect_obj] if isinstance(rect_obj, pikepdf.Array) else []
            susp = False
            reasons = []
            if ca_val is not None and ca_val <= 0.05:
                susp = True
                reasons.append(f"zero_opacity_annot_CA={ca_val}")
            if subtype == "/Watermark":
                susp = True
                reasons.append("watermark_annotation_subtype")
            kw_susp, kw_reason = _is_suspicious_text(contents)
            if kw_susp and kw_reason:
                reasons.append(kw_reason)

            annot_findings.append(
                AnnotationFinding(
                    page=page_idx,
                    subtype=subtype,
                    contents=contents,
                    opacity_CA=ca_val,
                    rect=rect,
                    suspicious=susp,
                    reason=",".join(reasons) if reasons else None,
                )
            )

    return AuxiliaryFindings(
        metadata=metadata_findings,
        ocgs=ocg_findings,
        annotations=annot_findings,
    )


def sanitize_auxiliary(
    pdf: pikepdf.Pdf,
    options: SanitizeOptions,
) -> tuple[int, int, list[str], set[int]]:
    """Apply auxiliary sanitization for annotations, OCGs, and metadata.

    Returns (removed_annotations, removed_ocgs, scrubbed_metadata_keys, modified_pages).
    """
    removed_annots = 0
    removed_ocgs = 0
    scrubbed_keys: list[str] = []
    modified_pages: set[int] = set()

    # 1. Zero-opacity /Watermark, /Stamp, /FreeText annotations
    if options.strip_zero_opacity_annotations:
        for page_idx, page in enumerate(pdf.pages, start=1):
            if options.page_range is not None and page_idx not in options.page_range:
                continue
            annots = page.obj.get("/Annots")
            if not isinstance(annots, pikepdf.Array):
                continue
            kept: list[Any] = []
            page_changed = False
            for annot in annots:
                if isinstance(annot, pikepdf.Dictionary):
                    subtype = str(annot.get("/Subtype", ""))
                    ca_val = float(annot["/CA"]) if "/CA" in annot else None
                    is_target = subtype in ("/Watermark", "/Stamp", "/FreeText") and (
                        (ca_val is not None and ca_val <= options.alpha_threshold)
                        or subtype == "/Watermark"
                    )
                    if is_target:
                        removed_annots += 1
                        page_changed = True
                        continue
                kept.append(annot)
            if page_changed:
                modified_pages.add(page_idx)
                if kept:
                    page.obj["/Annots"] = pikepdf.Array(kept)
                else:
                    del page.obj["/Annots"]

    # 2. Suspicious OCGs (marked OFF or watermark-named)
    if options.strip_suspicious_ocgs:
        oc_props = pdf.Root.get("/OCProperties")
        if isinstance(oc_props, pikepdf.Dictionary):
            default_cfg = oc_props.get("/D")
            off_refs: set[tuple[int, int]] = set()
            if isinstance(default_cfg, pikepdf.Dictionary):
                off_arr = default_cfg.get("/OFF")
                if isinstance(off_arr, pikepdf.Array):
                    for item in off_arr:
                        if hasattr(item, "objgen"):
                            off_refs.add((int(item.objgen[0]), int(item.objgen[1])))

            ocgs = oc_props.get("/OCGs")
            removed_ocg_refs: set[tuple[int, int]] = set()
            if isinstance(ocgs, pikepdf.Array):
                kept_ocgs: list[Any] = []
                for ocg in ocgs:
                    if isinstance(ocg, pikepdf.Dictionary):
                        name = str(ocg.get("/Name", ""))
                        obj_key = (int(ocg.objgen[0]), int(ocg.objgen[1]))
                        kw_susp, _ = _is_suspicious_text(name)
                        is_hidden = obj_key in off_refs
                        if kw_susp or is_hidden:
                            removed_ocg_refs.add(obj_key)
                            removed_ocgs += 1
                            continue
                    kept_ocgs.append(ocg)
                if removed_ocg_refs:
                    if kept_ocgs:
                        oc_props["/OCGs"] = pikepdf.Array(kept_ocgs)
                    else:
                        del pdf.Root["/OCProperties"]

            # Clean OCG references from /D /OFF /ON /Order and page /Resources/Properties
            if removed_ocg_refs:
                if "/OCProperties" in pdf.Root and isinstance(default_cfg, pikepdf.Dictionary):
                    for arr_key in ("/OFF", "/ON", "/Order"):
                        arr = default_cfg.get(arr_key)
                        if isinstance(arr, pikepdf.Array):
                            default_cfg[arr_key] = pikepdf.Array(
                                [
                                    x
                                    for x in arr
                                    if not (
                                        hasattr(x, "objgen")
                                        and (int(x.objgen[0]), int(x.objgen[1])) in removed_ocg_refs
                                    )
                                ]
                            )

                for page_idx, page in enumerate(pdf.pages, start=1):
                    res = page.obj.get("/Resources")
                    if isinstance(res, pikepdf.Dictionary):
                        props = res.get("/Properties")
                        if isinstance(props, pikepdf.Dictionary):
                            to_del = [
                                k
                                for k, v in props.items()
                                if hasattr(v, "objgen")
                                and (int(v.objgen[0]), int(v.objgen[1])) in removed_ocg_refs
                            ]
                            for k in to_del:
                                del props[k]
                                modified_pages.add(page_idx)

    # 3. Metadata scrubbing (opt-in via options.scrub_metadata or specific keys)
    if options.scrub_metadata:
        target_keys = set(options.scrub_metadata_keys or [])
        if hasattr(pdf, "docinfo") and isinstance(pdf.docinfo, pikepdf.Dictionary):
            for k in list(pdf.docinfo.keys()):
                k_str = str(k)
                if not target_keys or k_str in target_keys or k_str.lstrip("/") in target_keys:
                    del pdf.docinfo[k]
                    scrubbed_keys.append(f"info:{k_str}")
        if "/Metadata" in pdf.Root and (not target_keys or "xmp" in target_keys):
            del pdf.Root["/Metadata"]
            scrubbed_keys.append("xmp:/Metadata")

    return removed_annots, removed_ocgs, scrubbed_keys, modified_pages
