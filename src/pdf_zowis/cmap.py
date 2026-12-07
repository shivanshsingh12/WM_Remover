"""Font encoding and /ToUnicode CMap decoding utilities."""

from __future__ import annotations

import codecs
import io
import re
from dataclasses import dataclass, field
from typing import Any

import pikepdf
from pdfminer.encodingdb import name2unicode

_BFCHAR_BLOCK_RE = re.compile(rb"beginbfchar\s*(.*?)\s*endbfchar", re.DOTALL)
_BFRANGE_BLOCK_RE = re.compile(rb"beginbfrange\s*(.*?)\s*endbfrange", re.DOTALL)
_CODESPACE_RE = re.compile(rb"begincodespacerange\s*(.*?)\s*endcodespacerange", re.DOTALL)
_HEX_RE = re.compile(rb"<([0-9A-Fa-f]+)>")

# Common PDF encoding fallbacks
_STANDARD_FALLBACK_MAP: dict[str, str] = {
    "/WinAnsiEncoding": "cp1252",
    "/MacRomanEncoding": "mac_roman",
}


def _hex_to_utf16_str(hex_bytes: bytes) -> str:
    raw = bytes.fromhex(hex_bytes.decode("ascii"))
    if len(raw) == 0:
        return ""
    if len(raw) % 2 == 1:
        raw = b"\x00" + raw
    try:
        return raw.decode("utf-16-be")
    except UnicodeDecodeError:
        return raw.decode("latin-1", errors="replace")


def parse_tounicode_cmap(data: bytes) -> tuple[dict[bytes, str], list[int]]:
    """Parse a PDF /ToUnicode CMap stream into code-bytes -> Unicode string map."""
    mapping: dict[bytes, str] = {}
    code_lengths: set[int] = set()

    for block in _CODESPACE_RE.findall(data):
        hex_tokens = _HEX_RE.findall(block)
        for i in range(0, len(hex_tokens) - 1, 2):
            code_lengths.add(max(1, len(hex_tokens[i]) // 2))

    for block in _BFCHAR_BLOCK_RE.findall(data):
        tokens = _HEX_RE.findall(block)
        for i in range(0, len(tokens) - 1, 2):
            src = bytes.fromhex(tokens[i].decode("ascii"))
            dst = _hex_to_utf16_str(tokens[i + 1])
            mapping[src] = dst
            code_lengths.add(len(src))

    for block in _BFRANGE_BLOCK_RE.findall(data):
        # Lines may be: <srcLo> <srcHi> <dstStart> OR <srcLo> <srcHi> [<dst1> <dst2> ...]
        lines = block.splitlines()
        buf = b""
        for line in lines:
            buf = (buf + b" " + line).strip()
            if not buf:
                continue
            if b"[" in buf and b"]" not in buf:
                continue
            tokens_in_line = _HEX_RE.findall(buf)
            if b"[" in buf and b"]" in buf and len(tokens_in_line) >= 2:
                src_lo = int(tokens_in_line[0], 16)
                src_hi = int(tokens_in_line[1], 16)
                byte_len = max(1, len(tokens_in_line[0]) // 2)
                code_lengths.add(byte_len)
                arr_part = buf[buf.index(b"[") + 1 : buf.index(b"]")]
                dst_tokens = _HEX_RE.findall(arr_part)
                for offset, dst_hex in enumerate(dst_tokens):
                    code_val = src_lo + offset
                    if code_val > src_hi:
                        break
                    mapping[code_val.to_bytes(byte_len, "big")] = _hex_to_utf16_str(dst_hex)
            elif len(tokens_in_line) >= 3:
                # May have multiple triples on a line
                for j in range(0, len(tokens_in_line) - 2, 3):
                    src_lo = int(tokens_in_line[j], 16)
                    src_hi = int(tokens_in_line[j + 1], 16)
                    dst_start = int(tokens_in_line[j + 2], 16)
                    byte_len = max(1, len(tokens_in_line[j]) // 2)
                    code_lengths.add(byte_len)
                    span = min(src_hi - src_lo + 1, 4096)
                    for offset in range(span):
                        src_bytes = (src_lo + offset).to_bytes(byte_len, "big")
                        dst_cp = dst_start + offset
                        try:
                            dst_char = chr(dst_cp)
                        except ValueError:
                            dst_char = ""
                        mapping[src_bytes] = dst_char
            buf = b""

    sorted_lengths = sorted(code_lengths, reverse=True) if code_lengths else [1]
    return mapping, sorted_lengths


@dataclass
class FontDecoder:
    font_name: str
    tounicode: dict[bytes, str] = field(default_factory=dict)
    code_lengths: list[int] = field(default_factory=lambda: [1])
    base_encoding: str = "cp1252"
    differences: dict[int, str] = field(default_factory=dict)
    is_two_byte: bool = False

    def decode_bytes(self, raw: bytes) -> str:
        if not raw:
            return ""
        if self.tounicode:
            out: list[str] = []
            idx = 0
            n = len(raw)
            while idx < n:
                matched = False
                for clen in self.code_lengths:
                    if idx + clen <= n:
                        chunk = raw[idx : idx + clen]
                        if chunk in self.tounicode:
                            out.append(self.tounicode[chunk])
                            idx += clen
                            matched = True
                            break
                if not matched:
                    b = raw[idx]
                    if b in self.differences:
                        out.append(self.differences[b])
                    else:
                        out.append(bytes([b]).decode(self.base_encoding, errors="replace"))
                    idx += 1
            return "".join(out)

        if self.is_two_byte and len(raw) % 2 == 0:
            # Identity-H fallback without ToUnicode: check UTF-16BE vs ASCII-like pairs
            try:
                decoded = raw.decode("utf-16-be")
                if all(ch.isprintable() or ch.isspace() for ch in decoded):
                    return decoded
            except UnicodeDecodeError:
                pass

        if self.differences:
            out = []
            for b in raw:
                if b in self.differences:
                    out.append(self.differences[b])
                else:
                    out.append(bytes([b]).decode(self.base_encoding, errors="replace"))
            return "".join(out)

        return raw.decode(self.base_encoding, errors="replace")


def _pdf_obj_to_bytes(obj: Any) -> bytes:
    if isinstance(obj, pikepdf.String):
        return bytes(obj)
    if isinstance(obj, bytes):
        return obj
    if isinstance(obj, str):
        return obj.encode("latin-1", errors="replace")
    return b""


class FontDecoderCache:
    """Caches FontDecoder instances per font dictionary in a PDF."""

    def __init__(self) -> None:
        self._cache: dict[tuple[int, int] | str, FontDecoder] = {}

    def get_decoder(
        self, font_id: str | None, resources: pikepdf.Dictionary | None
    ) -> FontDecoder:
        if not font_id or not isinstance(resources, pikepdf.Dictionary):
            return FontDecoder(font_name=font_id or "/Unknown")

        fonts_dict = resources.get("/Font")
        if not isinstance(fonts_dict, pikepdf.Dictionary):
            return FontDecoder(font_name=font_id)

        font_key = font_id if font_id.startswith("/") else f"/{font_id}"
        font_obj = fonts_dict.get(font_key)
        if not isinstance(font_obj, pikepdf.Dictionary):
            return FontDecoder(font_name=font_key)

        try:
            cache_key: tuple[int, int] | str = (
                (int(font_obj.objgen[0]), int(font_obj.objgen[1]))
                if font_obj.objgen != (0, 0)
                else f"inline:{font_key}:{id(font_obj)}"
            )
        except Exception:
            cache_key = f"inline:{font_key}"

        if cache_key in self._cache:
            return self._cache[cache_key]

        decoder = self._build_decoder(font_key, font_obj)
        self._cache[cache_key] = decoder
        return decoder

    def _build_decoder(self, font_key: str, font_obj: pikepdf.Dictionary) -> FontDecoder:
        tounicode_map: dict[bytes, str] = {}
        code_lengths = [1]

        to_unicode = font_obj.get("/ToUnicode")
        if isinstance(to_unicode, pikepdf.Stream):
            try:
                tounicode_map, code_lengths = parse_tounicode_cmap(to_unicode.read_bytes())
            except Exception:
                tounicode_map, code_lengths = {}, [1]

        base_encoding = "cp1252"
        differences: dict[int, str] = {}
        enc = font_obj.get("/Encoding")
        is_two_byte = False

        if isinstance(enc, pikepdf.Name):
            enc_name = str(enc)
            if enc_name in _STANDARD_FALLBACK_MAP:
                base_encoding = _STANDARD_FALLBACK_MAP[enc_name]
            elif enc_name in ("/Identity-H", "/Identity-V"):
                is_two_byte = True
        elif isinstance(enc, pikepdf.Dictionary):
            base_enc_name = str(enc.get("/BaseEncoding", "/WinAnsiEncoding"))
            base_encoding = _STANDARD_FALLBACK_MAP.get(base_enc_name, "cp1252")
            diffs = enc.get("/Differences")
            if isinstance(diffs, pikepdf.Array):
                current_code = 0
                for item in diffs:
                    if isinstance(item, (int, float)):
                        current_code = int(item)
                    elif isinstance(item, pikepdf.Name):
                        glyph_name = str(item).lstrip("/")
                        try:
                            differences[current_code] = name2unicode(glyph_name)
                        except KeyError:
                            pass
                        current_code += 1

        if str(font_obj.get("/Subtype", "")) == "/Type0" and not tounicode_map:
            is_two_byte = True

        # Ensure codecs exist
        try:
            codecs.lookup(base_encoding)
        except LookupError:
            base_encoding = "cp1252"

        return FontDecoder(
            font_name=font_key,
            tounicode=tounicode_map,
            code_lengths=code_lengths,
            base_encoding=base_encoding,
            differences=differences,
            is_two_byte=is_two_byte,
        )


def decode_text_operands(
    op: str,
    operands: list[Any],
    decoder: FontDecoder,
) -> str:
    """Decode text payload from Tj, TJ, ', or \" operators."""
    if not operands:
        return ""
    if op == "Tj" or op == "'":
        return decoder.decode_bytes(_pdf_obj_to_bytes(operands[0]))
    if op == '"':
        if len(operands) >= 3:
            return decoder.decode_bytes(_pdf_obj_to_bytes(operands[2]))
        return ""
    if op == "TJ":
        arr = operands[0]
        if not isinstance(arr, (pikepdf.Array, list, tuple)):
            return decoder.decode_bytes(_pdf_obj_to_bytes(arr))
        parts: list[str] = []
        for elem in arr:
            if isinstance(elem, (int, float)):
                # Large negative kerning often acts as word space
                if float(elem) <= -250.0 and parts and not parts[-1].endswith(" "):
                    parts.append(" ")
            else:
                parts.append(decoder.decode_bytes(_pdf_obj_to_bytes(elem)))
        return "".join(parts)
    return ""
