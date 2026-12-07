"""Pre-flight inspection, encryption, digital signature, and safety guards."""

from __future__ import annotations

import io
import re
from typing import Any

import pikepdf

from pdf_zowis.models import PreFlightInfo

MAX_STREAM_BYTES = 100 * 1024 * 1024  # 100 MB decompression bomb cap (NFR-5.5)
MAX_RECURSION_DEPTH = 16  # Recursion depth cap (NFR-5.5)

_PDF_HEADER_RE = re.compile(rb"%PDF-(\d+\.\d+)")
_EOF_RE = re.compile(rb"%%EOF")


class PdfZowisError(Exception):
    """Base error for PDF-ZOWIS."""


class InvalidPdfError(PdfZowisError):
    """Raised when input bytes do not form a valid PDF."""


class PasswordRequiredError(PdfZowisError):
    """Raised when a PDF is encrypted and requires a valid password."""


class SignedPdfBlockedError(PdfZowisError):
    """Raised when sanitization is attempted on a signed PDF without confirmation."""


class PolicyNotAcknowledgedError(PdfZowisError):
    """Raised when authorized-use policy acknowledgment is missing."""


class VisualVerificationFailedError(PdfZowisError):
    """Raised when post-sanitization visual MSE > 0 without override."""


class StreamSizeExceededError(PdfZowisError):
    """Raised when a decompressed PDF stream exceeds MAX_STREAM_BYTES."""


def open_pdf_bytes(pdf_bytes: bytes, password: str | None = None) -> pikepdf.Pdf:
    """Validate PDF header and open PDF with pikepdf, handling encryption."""
    if not pdf_bytes or not _PDF_HEADER_RE.search(pdf_bytes[:1024]):
        raise InvalidPdfError("Missing or invalid %PDF- header in input document.")

    try:
        return pikepdf.open(io.BytesIO(pdf_bytes), password=password or "")
    except pikepdf.PasswordError as exc:
        raise PasswordRequiredError(
            "PDF is password-protected and requires a valid decryption password."
        ) from exc
    except pikepdf.PdfError as exc:
        raise InvalidPdfError(f"Failed to parse PDF structure: {exc}") from exc


def safe_read_stream_bytes(stream: pikepdf.Stream, max_bytes: int = MAX_STREAM_BYTES) -> bytes:
    """Decompress a pikepdf stream while enforcing decompression bomb caps."""
    try:
        raw_len = int(stream.get("/Length", 0))
        if raw_len > max_bytes:
            raise StreamSizeExceededError(
                f"Stream declared length {raw_len} exceeds cap of {max_bytes} bytes."
            )
    except (TypeError, ValueError):
        pass

    data = stream.read_bytes()
    if len(data) > max_bytes:
        raise StreamSizeExceededError(
            f"Decompressed stream size {len(data)} exceeds cap of {max_bytes} bytes."
        )
    return data


def _obj_key(obj: Any) -> tuple[int, int] | None:
    try:
        gen = obj.objgen
        if gen != (0, 0):
            return (int(gen[0]), int(gen[1]))
    except Exception:
        return None
    return None


def _collect_signature_fields(pdf: pikepdf.Pdf) -> tuple[bool, list[str], bool]:
    """Detect /AcroForm /Sig fields, /Perms locks, and page /Widget /Sig annotations."""
    sig_names: list[str] = []
    has_perms_lock = False

    root = pdf.Root
    perms = root.get("/Perms")
    if isinstance(perms, pikepdf.Dictionary):
        for key in ("/DocMDP", "/UR3", "/UR"):
            if key in perms:
                has_perms_lock = True

    visited: set[tuple[int, int]] = set()

    def walk_field(field: Any, depth: int = 0) -> None:
        if depth > MAX_RECURSION_DEPTH or not isinstance(field, pikepdf.Dictionary):
            return
        key = _obj_key(field)
        if key is not None:
            if key in visited:
                return
            visited.add(key)

        ft = str(field.get("/FT", ""))
        v_obj = field.get("/V")
        is_sig = ft == "/Sig"
        if isinstance(v_obj, pikepdf.Dictionary):
            v_type = str(v_obj.get("/Type", ""))
            if v_type == "/Sig" or "/ByteRange" in v_obj or "/Contents" in v_obj:
                is_sig = True

        if is_sig:
            name = str(field.get("/T", f"Signature_{len(sig_names) + 1}"))
            if name not in sig_names:
                sig_names.append(name)

        kids = field.get("/Kids")
        if isinstance(kids, pikepdf.Array):
            for kid in kids:
                walk_field(kid, depth + 1)

    acroform = root.get("/AcroForm")
    if isinstance(acroform, pikepdf.Dictionary):
        fields = acroform.get("/Fields")
        if isinstance(fields, pikepdf.Array):
            for f in fields:
                walk_field(f, 0)

    for page in pdf.pages:
        annots = page.obj.get("/Annots")
        if isinstance(annots, pikepdf.Array):
            for annot in annots:
                if isinstance(annot, pikepdf.Dictionary):
                    subtype = str(annot.get("/Subtype", ""))
                    if subtype == "/Widget":
                        walk_field(annot, 0)

    is_signed = bool(sig_names) or has_perms_lock
    return is_signed, sig_names, has_perms_lock


def run_preflight(pdf_bytes: bytes, pdf: pikepdf.Pdf) -> PreFlightInfo:
    """Inspect PDF version, encryption, digital signatures, and incremental updates."""
    match = _PDF_HEADER_RE.search(pdf_bytes[:1024])
    pdf_version = match.group(1).decode("ascii", errors="replace") if match else str(pdf.pdf_version)

    eof_count = len(_EOF_RE.findall(pdf_bytes))
    is_linearized = bool(getattr(pdf, "is_linearized", False))
    # Linearized PDFs normally carry 2 %%EOF markers (hint + body); >1 non-linearized or >2 linearized => incremental
    has_incremental = (eof_count > 2) if is_linearized else (eof_count > 1)

    is_encrypted = bool(pdf.is_encrypted)
    allow = pdf.allow
    permissions_restricted = is_encrypted and not (
        allow.modify_assembly and allow.modify_other and allow.extract
    )

    is_signed, sig_fields, has_perms_lock = _collect_signature_fields(pdf)

    return PreFlightInfo(
        pdf_version=pdf_version,
        page_count=len(pdf.pages),
        is_encrypted=is_encrypted,
        requires_password=False,
        encryption_permissions_restricted=permissions_restricted,
        is_digitally_signed=is_signed,
        signature_fields=sig_fields,
        has_perms_lock=has_perms_lock,
        has_incremental_updates=has_incremental,
        eof_count=eof_count,
        is_linearized=is_linearized,
    )
