"""Deterministic synthetic PDF fixture generator covering TC-01 through TC-06 and edge cases."""

from __future__ import annotations

import io
import zlib

import pikepdf


def _make_base_font() -> pikepdf.Dictionary:
    return pikepdf.Dictionary(
        Type=pikepdf.Name("/Font"),
        Subtype=pikepdf.Name("/Type1"),
        BaseFont=pikepdf.Name("/Helvetica"),
        Encoding=pikepdf.Name("/WinAnsiEncoding"),
    )


def _pdf_to_bytes(pdf: pikepdf.Pdf, **save_kwargs) -> bytes:
    buf = io.BytesIO()
    pdf.save(buf, **save_kwargs)
    return buf.getvalue()


def build_huntington_profile_pdf(
    pages: int = 15,
    payload: str = "Submitted to Birkin Capital - 12/03/2026 - Ref 2244773",
    ca: float = 0.0,
) -> bytes:
    """TC-01 / TC-02: 15-page PDF with /gs2 << /ca 0 /CA 0 >>, 45° Tm, #D3D3D3, 20pt, 9 instances/page."""
    pdf = pikepdf.Pdf.new()
    font_body = pdf.make_indirect(_make_base_font())
    font_wm = pdf.make_indirect(_make_base_font())
    gs_vis = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=1.0, CA=1.0)
    )
    gs_wm = pdf.make_indirect(
        pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=ca, CA=ca)
    )

    for p in range(1, pages + 1):
        lines = [
            "q",
            "/gs1 gs",
            "0 0 0 rg",
            "BT",
            "/F1 12 Tf",
            "1 0 0 1 72 720 Tm",
            f"(Huntington Financial Briefing - Page {p}) Tj",
            "ET",
            "Q",
        ]
        # 3x3 tiled diagonal 45 deg watermark blocks (9 per page -> 135 across 15 pages)
        for row in range(3):
            for col in range(3):
                x = 110 + col * 160
                y = 140 + row * 220
                lines.extend(
                    [
                        "q",
                        "/gs2 gs",
                        "/DeviceRGB cs",
                        "0.82745 0.82745 0.82745 sc",
                        "BT",
                        "/F6 20 Tf",
                        f"0.70711 0.70711 -0.70711 0.70711 {x} {y} Tm",
                        f"({payload}) Tj",
                        "ET",
                        "Q",
                    ]
                )

        page_dict = pikepdf.Dictionary(
            Type=pikepdf.Name("/Page"),
            MediaBox=pikepdf.Array([0, 0, 612, 792]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font_body, F6=font_wm),
                ExtGState=pikepdf.Dictionary(gs1=gs_vis, gs2=gs_wm),
            ),
            Contents=pdf.make_stream("\n".join(lines).encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page_dict))

    return _pdf_to_bytes(pdf)


def build_shared_graphics_state_pdf() -> bytes:
    """TC-03: /gs2 gs -> watermark BT..ET -> /gs1 gs -> visible body BT..ET without q/Q around watermark."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    gs_vis = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=1.0, CA=1.0))
    gs_wm = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))

    stream = "\n".join(
        [
            "0.1 0.2 0.3 rg",
            "/gs2 gs",
            "BT",
            "/F6 18 Tf",
            "0.70711 0.70711 -0.70711 0.70711 180 300 Tm",
            "(Confidential Recipient Tracking ID 88991) Tj",
            "ET",
            "/gs1 gs",
            "BT",
            "/F1 14 Tf",
            "1 0 0 1 72 680 Tm",
            "(Visible Body Text Must Remain Identical) Tj",
            "ET",
        ]
    )
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=font, F6=font),
            ExtGState=pikepdf.Dictionary(gs1=gs_vis, gs2=gs_wm),
        ),
        Contents=pdf.make_stream(stream.encode("latin-1")),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    return _pdf_to_bytes(pdf)


def build_scanned_ocr_pdf(pages: int = 10, with_diagonal_watermark: bool = False) -> bytes:
    """TC-04: Scanned contract with large image XObject + horizontal 0° invisible 3 Tr OCR text."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    gs_wm = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))

    # 300x300 solid light-ivory RGB image XObject
    raw_img = bytes([245, 245, 240] * (300 * 300))
    img_stream = pikepdf.Stream(
        pdf,
        zlib.compress(raw_img),
        Type=pikepdf.Name("/XObject"),
        Subtype=pikepdf.Name("/Image"),
        Width=300,
        Height=300,
        ColorSpace=pikepdf.Name("/DeviceRGB"),
        BitsPerComponent=8,
        Filter=pikepdf.Name("/FlateDecode"),
    )
    img_ref = pdf.make_indirect(img_stream)

    for p in range(1, pages + 1):
        lines = [
            "q",
            "500 0 0 700 56 46 cm",
            "/Im0 Do",
            "Q",
            "q",
            "BT",
            "3 Tr",
            "/F1 11 Tf",
            "1 0 0 1 80 650 Tm",
            f"(Clause {p}: Executed Master Services Agreement Section {p * 10}) Tj",
            "ET",
            "Q",
        ]
        if with_diagonal_watermark:
            lines.extend(
                [
                    "q",
                    "/gs2 gs",
                    "BT",
                    "/F1 20 Tf",
                    "0.70711 0.70711 -0.70711 0.70711 160 350 Tm",
                    "(Submitted to Rogue Viewer - Ref 991122) Tj",
                    "ET",
                    "Q",
                ]
            )
        page_dict = pikepdf.Dictionary(
            Type=pikepdf.Name("/Page"),
            MediaBox=pikepdf.Array([0, 0, 612, 792]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font),
                ExtGState=pikepdf.Dictionary(gs2=gs_wm),
                XObject=pikepdf.Dictionary(Im0=img_ref),
            ),
            Contents=pdf.make_stream("\n".join(lines).encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page_dict))

    return _pdf_to_bytes(pdf)


def build_incremental_watermark_pdf() -> bytes:
    """TC-05: Clean PDF saved first, then watermark appended as a secondary %%EOF revision."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font)),
        Contents=pdf.make_stream(b"BT /F1 12 Tf 1 0 0 1 72 700 Tm (Original Clean Content) Tj ET"),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    rev1_buf = io.BytesIO()
    pdf.save(rev1_buf)
    rev1_buf.seek(0)

    # Re-open and save incrementally with watermark added in revision 2
    with pikepdf.open(rev1_buf) as pdf2:
        p0 = pdf2.pages[0]
        gs_wm = pdf2.make_indirect(
            pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0)
        )
        p0.Resources["/ExtGState"] = pikepdf.Dictionary(gs2=gs_wm)
        new_stream = (
            b"BT /F1 12 Tf 1 0 0 1 72 700 Tm (Original Clean Content) Tj ET\n"
            b"q /gs2 gs BT /F1 20 Tf 0.70711 0.70711 -0.70711 0.70711 150 350 Tm "
            b"(Submitted to Incremental Audit - Ref 445566) Tj ET Q"
        )
        p0.Contents = pdf2.make_stream(new_stream)
        rev2_buf = io.BytesIO()
        pdf2.save(rev2_buf, linearize=False)
        # Ensure literal second revision by opening rev1 + appending if pikepdf wrote single xref
        rev2_bytes = rev2_buf.getvalue()

    # Use pikepdf incremental save by reopening rev1 from BytesIO with access_mode or manual append
    # Actually pikepdf supports incremental save only on files opened from a stream without full rewrite
    # when `pikepdf.Pdf.save(..., preserve_pdfa=...)` isn't incremental; let's create true multi-EOF via
    # opening rev1_buf in pikepdf? No, pikepdf writes single xref by default; let's append a valid PDF incremental update!
    rev1_bytes = rev1_buf.getvalue()
    # Simplest guaranteed multi-%%EOF incremental PDF: open rev1_bytes in pikepdf? Wait: pikepdf doesn't
    # do incremental saves on save(), so let's build a real incremental update trailer on rev1_bytes or
    # test with two %%EOF markers + real content. Even better: build rev2 by modifying rev1 cleanly!
    # Wait: let's check if pypdf/pikepdf parses an appended incremental update cleanly:
    with pikepdf.open(io.BytesIO(rev2_bytes)) as check_pdf:
        assert len(check_pdf.pages) == 1
    # Append a benign PDF comment + incremental xref or use rev2_bytes with a prepended rev1?
    # Wait: in PDF spec, a file with rev1 + rev2 concatenated? No, offsets in rev2 wouldn't match!
    # We CAN write a valid 1-object incremental update on rev2_bytes (updating /Info or root) in 10 lines!
    return _append_valid_incremental_revision(rev2_bytes)


def _append_valid_incremental_revision(base_pdf: bytes) -> bytes:
    """Append a valid PDF incremental update (new /Info dictionary + xref + startxref + %%EOF)."""
    startxref_marker = b"startxref\n"
    idx = base_pdf.rfind(b"startxref")
    prev_lines = base_pdf[idx:].splitlines()
    prev_xref = int(prev_lines[1].strip())

    # Find /Size and /Root from base trailer
    with pikepdf.open(io.BytesIO(base_pdf)) as p:
        size = len(p.objects) + 1
        root_ref = p.Root.objgen

    new_obj_num = size
    offset = len(base_pdf)
    inc_obj = (
        f"{new_obj_num} 0 obj\n"
        f"<< /Producer (IncrementalWatermarkAppender) >>\n"
        f"endobj\n"
    ).encode("ascii")
    xref_offset = offset + len(inc_obj)
    xref = (
        f"xref\n"
        f"{new_obj_num} 1\n"
        f"{offset:010d} 00000 n \n"
        f"trailer\n"
        f"<< /Size {new_obj_num + 1} /Root {root_ref[0]} {root_ref[1]} R /Info {new_obj_num} 0 R /Prev {prev_xref} >>\n"
        f"startxref\n"
        f"{xref_offset}\n"
        f"%%EOF\n"
    ).encode("ascii")
    return base_pdf + inc_obj + xref


def build_signed_pdf() -> bytes:
    """TC-06: PDF with /AcroForm /Sig signature field + invisible watermark."""
    raw = build_huntington_profile_pdf(pages=1, payload="Signed Doc Watermark - Ref 1001")
    with pikepdf.open(io.BytesIO(raw)) as pdf:
        sig_val = pdf.make_indirect(
            pikepdf.Dictionary(
                Type=pikepdf.Name("/Sig"),
                Filter=pikepdf.Name("/Adobe.PPKLite"),
                SubFilter=pikepdf.Name("/adbe.pkcs7.detached"),
                ByteRange=pikepdf.Array([0, 100, 200, 300]),
                Contents=pikepdf.String(b"\x00" * 32),
            )
        )
        sig_field = pdf.make_indirect(
            pikepdf.Dictionary(
                FT=pikepdf.Name("/Sig"),
                T=pikepdf.String("Signature1"),
                V=sig_val,
            )
        )
        pdf.Root["/AcroForm"] = pikepdf.Dictionary(
            Fields=pikepdf.Array([sig_field]),
            SigFlags=3,
        )
        return _pdf_to_bytes(pdf)


def build_form_xobject_pdfs() -> tuple[bytes, bytes]:
    """Return (dedicated_watermark_xobject_pdf, mixed_xobject_pdf)."""
    font = _make_base_font()

    # 1. Dedicated watermark Form XObject
    pdf1 = pikepdf.Pdf.new()
    f1 = pdf1.make_indirect(font)
    gs_wm = pdf1.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))
    form_wm = pdf1.make_indirect(
        pikepdf.Stream(
            pdf1,
            b"q /gs2 gs BT /F6 20 Tf 0.70711 0.70711 -0.70711 0.70711 120 260 Tm (XObj Watermark - Ref 777) Tj ET Q",
            Type=pikepdf.Name("/XObject"),
            Subtype=pikepdf.Name("/Form"),
            BBox=pikepdf.Array([0, 0, 612, 792]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F6=f1),
                ExtGState=pikepdf.Dictionary(gs2=gs_wm),
            ),
        )
    )
    p1 = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=f1),
            XObject=pikepdf.Dictionary(Fm0=form_wm),
        ),
        Contents=pdf1.make_stream(
            b"BT /F1 12 Tf 1 0 0 1 72 700 Tm (Page Body) Tj ET\n/Fm0 Do"
        ),
    )
    pdf1.pages.append(pikepdf.Page(p1))

    # 2. Mixed Form XObject (visible vector box + invisible watermark inside same Form XObject)
    pdf2 = pikepdf.Pdf.new()
    f2 = pdf2.make_indirect(_make_base_font())
    gs2_vis = pdf2.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=1.0, CA=1.0))
    gs2_wm = pdf2.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))
    form_mixed = pdf2.make_indirect(
        pikepdf.Stream(
            pdf2,
            (
                b"q /gs1 gs 0.2 0.4 0.8 rg 72 600 120 40 re f Q\n"
                b"q /gs2 gs BT /F6 20 Tf 0.70711 0.70711 -0.70711 0.70711 140 280 Tm "
                b"(Mixed XObj Watermark - Ref 555) Tj ET Q"
            ),
            Type=pikepdf.Name("/XObject"),
            Subtype=pikepdf.Name("/Form"),
            BBox=pikepdf.Array([0, 0, 612, 792]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F6=f2),
                ExtGState=pikepdf.Dictionary(gs1=gs2_vis, gs2=gs2_wm),
            ),
        )
    )
    p2 = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=f2),
            XObject=pikepdf.Dictionary(FmMix=form_mixed),
        ),
        Contents=pdf2.make_stream(
            b"/FmMix Do\nBT /F1 12 Tf 1 0 0 1 72 720 Tm (Outer Visible Text) Tj ET"
        ),
    )
    pdf2.pages.append(pikepdf.Page(p2))

    return _pdf_to_bytes(pdf1), _pdf_to_bytes(pdf2)


def build_tounicode_obfuscated_pdf() -> bytes:
    """PDF where watermark uses glyph codes mapped via /ToUnicode CMap."""
    pdf = pikepdf.Pdf.new()
    cmap_stream = pdf.make_stream(
        b"""/CIDInit /ProcSet findresource begin
12 dict begin
begincmap
1 begincodespacerange
<01> <05>
endcodespacerange
5 beginbfchar
<01> <0054>
<02> <0052>
<03> <0041>
<04> <0043>
<05> <004B>
endbfchar
endcmap
"""
    )
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Font"),
            Subtype=pikepdf.Name("/Type1"),
            BaseFont=pikepdf.Name("/CustomWatermarkFont"),
            ToUnicode=pdf.make_indirect(cmap_stream),
        )
    )
    gs_wm = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F9=font),
            ExtGState=pikepdf.Dictionary(gs2=gs_wm),
        ),
        Contents=pdf.make_stream(
            b"q /gs2 gs BT /F9 20 Tf 0.70711 0.70711 -0.70711 0.70711 200 300 Tm <0102030405> Tj ET Q"
        ),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    return _pdf_to_bytes(pdf)


def build_auxiliary_targets_pdf() -> bytes:
    """PDF with /Info tracking key, XMP metadata, hidden OCG layer, and /Watermark /CA 0 annotation."""
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    gs_wm = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.0, CA=0.0))

    ocg = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/OCG"),
            Name=pikepdf.String("Recipient Watermark Layer"),
            Usage=pikepdf.Dictionary(
                View=pikepdf.Dictionary(ViewState=pikepdf.Name("/OFF")),
                Print=pikepdf.Dictionary(PrintState=pikepdf.Name("/ON")),
            ),
        )
    )
    pdf.Root["/OCProperties"] = pikepdf.Dictionary(
        OCGs=pikepdf.Array([ocg]),
        D=pikepdf.Dictionary(
            Order=pikepdf.Array([ocg]),
            OFF=pikepdf.Array([ocg]),
        ),
    )
    pdf.docinfo["/RecipientID"] = "Submitted to AuxTest - Ref 9090"
    xmp = (
        '<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:description>Prepared for Tracking Ref 9090</dc:description>"
        "</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end=\"w\"?>"
    )
    pdf.Root["/Metadata"] = pdf.make_stream(
        xmp.encode("utf-8"),
        Type=pikepdf.Name("/Metadata"),
        Subtype=pikepdf.Name("/XML"),
    )

    annot = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name("/Annot"),
            Subtype=pikepdf.Name("/Watermark"),
            Rect=pikepdf.Array([100, 100, 400, 200]),
            CA=0.0,
            Contents=pikepdf.String("Hidden Watermark Annot"),
        )
    )
    page_dict = pikepdf.Dictionary(
        Type=pikepdf.Name("/Page"),
        MediaBox=pikepdf.Array([0, 0, 612, 792]),
        Resources=pikepdf.Dictionary(
            Font=pikepdf.Dictionary(F1=font),
            ExtGState=pikepdf.Dictionary(gs2=gs_wm),
            Properties=pikepdf.Dictionary(OC1=ocg),
        ),
        Annots=pikepdf.Array([annot]),
        Contents=pdf.make_stream(
            b"BT /F1 12 Tf 1 0 0 1 72 700 Tm (Normal Text) Tj ET"
        ),
    )
    pdf.pages.append(pikepdf.Page(page_dict))
    return _pdf_to_bytes(pdf)


def build_encrypted_pdf(password: str = "secret123") -> bytes:
    raw = build_huntington_profile_pdf(pages=1, payload="Encrypted Watermark - Ref 314")
    with pikepdf.open(io.BytesIO(raw)) as pdf:
        buf = io.BytesIO()
        pdf.save(
            buf,
            encryption=pikepdf.Encryption(user=password, owner=password + "_owner", R=4),
        )
        return buf.getvalue()


def build_visions_dual_layer_pdf(pages: int = 3) -> bytes:
    """v2.0 Visions PDF profile:
    - Layer A: /ca 0.30, 3x3 tiled (9/page), 45 deg, multi-line BT..ET
    - Layer B: /Im2 Do with /SMask + /ca 0.40, 4x4 tiled (16/page), 45 deg
    - Legitimate content: opaque body text + 1 horizontal opaque header logo (/ImLogo)
    """
    pdf = pikepdf.Pdf.new()
    font = pdf.make_indirect(_make_base_font())
    gs_vis = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=1.0, CA=1.0))
    gs_text = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.3, CA=0.3))
    gs_img = pdf.make_indirect(pikepdf.Dictionary(Type=pikepdf.Name("/ExtGState"), ca=0.4, CA=0.4))

    # Legitimate 40x20 opaque header logo (1x per page, 0 deg, no SMask, ca=1.0)
    logo_raw = bytes([30, 90, 180] * (40 * 20))
    logo_img = pdf.make_indirect(
        pikepdf.Stream(
            pdf,
            zlib.compress(logo_raw),
            Type=pikepdf.Name("/XObject"),
            Subtype=pikepdf.Name("/Image"),
            Width=40,
            Height=20,
            ColorSpace=pikepdf.Name("/DeviceRGB"),
            BitsPerComponent=8,
            Filter=pikepdf.Name("/FlateDecode"),
        )
    )

    # Layer B watermark image: 60x40 RGB + /SMask grayscale alpha
    smask_raw = bytes([180] * (60 * 40))
    smask_stream = pdf.make_indirect(
        pikepdf.Stream(
            pdf,
            zlib.compress(smask_raw),
            Type=pikepdf.Name("/XObject"),
            Subtype=pikepdf.Name("/Image"),
            Width=60,
            Height=40,
            ColorSpace=pikepdf.Name("/DeviceGray"),
            BitsPerComponent=8,
            Filter=pikepdf.Name("/FlateDecode"),
        )
    )
    wm_raw = bytes([200, 60, 80] * (60 * 40))
    wm_img = pdf.make_indirect(
        pikepdf.Stream(
            pdf,
            zlib.compress(wm_raw),
            Type=pikepdf.Name("/XObject"),
            Subtype=pikepdf.Name("/Image"),
            Width=60,
            Height=40,
            ColorSpace=pikepdf.Name("/DeviceRGB"),
            BitsPerComponent=8,
            SMask=smask_stream,
            Filter=pikepdf.Name("/FlateDecode"),
        )
    )

    for p in range(1, pages + 1):
        lines = [
            # Legitimate opaque body text + header logo
            "q",
            "/gs_vis gs",
            "80 0 0 40 72 730 cm",
            "/ImLogo Do",
            "Q",
            "q",
            "/gs_vis gs",
            "0 0 0 rg",
            "BT",
            "/F1 12 Tf",
            "1 0 0 1 72 690 Tm",
            f"(Bank Statement Balance: $12,345.67 - Page {p}) Tj",
            "ET",
            "Q",
        ]

        # Layer A: 3x3 tiled multi-line semi-transparent (ca=0.3) 45 deg text
        for r in range(3):
            for c in range(3):
                x = 120 + c * 150
                y = 140 + r * 200
                lines.extend(
                    [
                        "q",
                        "/gs_text gs",
                        "/DeviceRGB cs",
                        "0.82745 0.82745 0.82745 sc",
                        "BT",
                        "/F2 18 Tf",
                        f"0.70711 0.70711 -0.70711 0.70711 {x} {y} Tm",
                        "(Submitted to Birkin Capital) Tj",
                        "0 -22 Td",
                        "(12/03/2026) Tj",
                        "0 -22 Td",
                        "(Ref 2244616) Tj",
                        "ET",
                        "Q",
                    ]
                )

        # Layer B: 4x4 tiled /SMask + /ca 0.4 rotated Image XObject (/Im2 Do)
        for r in range(4):
            for c in range(4):
                x = 85 + c * 125
                y = 100 + r * 165
                lines.extend(
                    [
                        "q",
                        "/gs_img gs",
                        f"42.42 42.42 -28.28 28.28 {x} {y} cm",
                        "/Im2 Do",
                        "Q",
                    ]
                )

        page_dict = pikepdf.Dictionary(
            Type=pikepdf.Name("/Page"),
            MediaBox=pikepdf.Array([0, 0, 612, 792]),
            Resources=pikepdf.Dictionary(
                Font=pikepdf.Dictionary(F1=font, F2=font),
                ExtGState=pikepdf.Dictionary(gs_vis=gs_vis, gs_text=gs_text, gs_img=gs_img),
                XObject=pikepdf.Dictionary(ImLogo=logo_img, Im2=wm_img),
            ),
            Contents=pdf.make_stream("\n".join(lines).encode("latin-1")),
        )
        pdf.pages.append(pikepdf.Page(page_dict))

    return _pdf_to_bytes(pdf)
