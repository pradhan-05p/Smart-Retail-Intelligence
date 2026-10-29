"""
CSV encoding/dialect detection and a streaming, bounded-memory record reader.

Parsing uses Python's RFC 4180-compatible ``csv`` module:
  * quoted fields with embedded delimiters, quotes ("" escaping) and newlines,
  * UTF-8 byte-order marks (stripped), UTF-16 with BOM, Windows-1252 and Latin-1,
  * mixed CRLF / LF / CR line endings (universal newlines, endings preserved for the parser),
  * comma, semicolon, tab and pipe delimiters.

Bytes that cannot be decoded are replaced with U+FFFD and the affected records are
flagged so validation can reject them explicitly (never silently altered data).
NUL bytes are treated the same way. A configurable maximum field size protects
against unterminated quotes swallowing the rest of a file.
"""

from __future__ import annotations

import codecs
import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from src.config import settings
from src.ingestion.errors import InvalidUpload

SUPPORTED_ENCODINGS: Dict[str, str] = {
    "utf-8": "UTF-8",
    "utf-16": "UTF-16 (byte-order mark required)",
    "cp1252": "Windows-1252 (Western European)",
    "latin-1": "ISO-8859-1 (Latin-1)",
}

SUPPORTED_DELIMITERS: Dict[str, str] = {
    ",": "Comma",
    ";": "Semicolon",
    "\t": "Tab",
    "|": "Pipe",
}

MAX_HEADER_NAME_LENGTH = 128

csv.field_size_limit(max(settings.CSV_MAX_FIELD_BYTES, 1024))


@dataclass
class EncodingInfo:
    encoding: str          # key of SUPPORTED_ENCODINGS
    codec: str             # Python codec actually used
    has_bom: bool
    confident: bool
    note: Optional[str] = None

    def to_dict(self) -> Dict[str, object]:
        return {
            "encoding": self.encoding,
            "label": SUPPORTED_ENCODINGS.get(self.encoding, self.encoding),
            "has_bom": self.has_bom,
            "confident": self.confident,
            "note": self.note,
        }


# File signatures that are never CSV text. "MZ" alone could start a real header,
# so executables are matched on the full DOS stub prefix.
_MAGIC = (
    (b"\x89PNG", "a PNG image"), (b"GIF8", "a GIF image"), (b"\xff\xd8\xff", "a JPEG image"),
    (b"%PDF", "a PDF document"), (b"\x7fELF", "an executable"), (b"MZ\x90\x00", "an executable"),
    (b"\x1f\x8b", "a gzip archive"), (b"Rar!", "a RAR archive"), (b"7z\xbc\xaf", "a 7-Zip archive"),
)


def _reject_binary(head: bytes) -> None:
    for magic, what in _MAGIC:
        if head.startswith(magic):
            raise InvalidUpload(f"This file is {what}, not CSV text.", code="binary_file",
                                hint="Upload a CSV text file.")
    sample = head[:8192]
    controls = sum(1 for b in sample if b < 32 and b not in (0, 9, 10, 13))
    if sample and controls / len(sample) > 0.05:
        raise InvalidUpload("The file contains binary data and cannot be read as CSV text.",
                            code="binary_file", hint="Upload a CSV text file.")
    if head.startswith(b"PK\x03\x04"):
        raise InvalidUpload(
            "This file is a ZIP archive (for example an .xlsx workbook), not CSV text.",
            code="binary_file",
            hint="Export the sheet as 'CSV UTF-8 (Comma delimited)' and upload the .csv file.",
        )
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        raise InvalidUpload(
            "This file is a legacy Excel/OLE document, not CSV text.",
            code="binary_file",
            hint="Export the sheet as CSV (UTF-8) and upload the .csv file.",
        )


def sniff_encoding(head: bytes, is_complete: bool, requested: Optional[str] = None) -> EncodingInfo:
    """Detect (or validate a requested) encoding from the first bytes of a file."""
    _reject_binary(head)

    if head.startswith(codecs.BOM_UTF8):
        if requested and requested not in ("utf-8",):
            raise InvalidUpload(
                f"The file starts with a UTF-8 byte-order mark but '{requested}' was requested.",
                code="encoding_mismatch",
            )
        return EncodingInfo("utf-8", "utf-8-sig", True, True, "UTF-8 byte-order mark detected and removed.")
    if head.startswith(codecs.BOM_UTF16_LE) or head.startswith(codecs.BOM_UTF16_BE):
        return EncodingInfo("utf-16", "utf-16", True, True, "UTF-16 byte-order mark detected.")

    nul_ratio = head.count(b"\x00") / max(len(head), 1)
    if nul_ratio > 0.2:
        raise InvalidUpload(
            "The file looks like UTF-16 text without a byte-order mark or binary data.",
            code="unsupported_encoding",
            hint="Re-save the file as CSV UTF-8.",
        )
    if nul_ratio > 0.01:
        raise InvalidUpload(
            "The file contains binary data (many NUL bytes) and cannot be read as CSV text.",
            code="binary_file",
        )

    if requested:
        if requested not in SUPPORTED_ENCODINGS:
            raise InvalidUpload(
                f"Unsupported encoding '{requested}'.",
                code="unsupported_encoding",
                details={"supported": list(SUPPORTED_ENCODINGS)},
            )
        if requested == "utf-16":
            raise InvalidUpload(
                "UTF-16 files must start with a byte-order mark.", code="unsupported_encoding"
            )
        return EncodingInfo(requested, requested, False, True, "Encoding chosen explicitly.")

    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        decoder.decode(head, final=is_complete)
        return EncodingInfo("utf-8", "utf-8", False, True, None)
    except UnicodeDecodeError as exc:
        return EncodingInfo(
            "cp1252",
            "cp1252",
            False,
            False,
            f"The file is not valid UTF-8 (first invalid byte at offset {exc.start}). "
            "It was decoded as Windows-1252; confirm or choose another encoding.",
        )


def decode_head(head: bytes, info: EncodingInfo, is_complete: bool) -> str:
    decoder = codecs.getincrementaldecoder(info.codec)(errors="replace")
    text = decoder.decode(head, final=is_complete)
    return text.lstrip("\ufeff")


def _sample_records(text: str, delimiter: str, is_complete: bool, limit: int) -> List[List[str]]:
    records: List[List[str]] = []
    try:
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, quotechar='"', doublequote=True)
        for row in reader:
            records.append(row)
            if len(records) > limit:
                break
    except csv.Error:
        pass
    if not is_complete and records and len(records) <= limit:
        records = records[:-1]  # last record may be cut by the sample boundary
    return records


def sniff_delimiter(text: str, is_complete: bool) -> Tuple[str, Dict[str, Dict[str, float]]]:
    scores: Dict[str, Dict[str, float]] = {}
    best: Tuple[float, int, int] = (-1.0, 0, 0)
    chosen = ","
    order = list(SUPPORTED_DELIMITERS)
    for idx, delim in enumerate(order):
        recs = [r for r in _sample_records(text, delim, is_complete, 200) if r and any(f.strip() for f in r)]
        counts = [len(r) for r in recs]
        if not counts:
            scores[delim] = {"columns": 0, "consistency": 0.0}
            continue
        mode, mode_n = Counter(counts).most_common(1)[0]
        consistency = mode_n / len(counts)
        score = consistency if mode > 1 else 0.0
        scores[delim] = {"columns": mode, "consistency": round(consistency, 4)}
        key = (score, mode, -idx)
        if key > (best[0], best[1], best[2]):
            best = key
            chosen = delim
    return chosen, scores


def line_ending_summary(text: str) -> Dict[str, object]:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    kinds = [name for name, n in (("CRLF", crlf), ("LF", lf), ("CR", cr)) if n > 0]
    return {"crlf": crlf, "lf": lf, "cr": cr, "style": "mixed" if len(kinds) > 1 else (kinds[0] if kinds else "none")}


def build_header(raw: List[str]) -> Tuple[List[str], List[Dict[str, object]]]:
    """Clean header names; returns (names, warnings). Never raises for fixable problems."""
    warnings: List[Dict[str, object]] = []
    names: List[str] = []
    seen: Dict[str, int] = {}
    for idx, value in enumerate(raw):
        name = "".join(ch for ch in str(value).replace("\ufeff", "") if ch >= " " and ch != "\x7f").strip()
        if not name:
            name = f"column_{idx + 1}"
            warnings.append({
                "code": "blank_header",
                "message": f"Column {idx + 1} has no header name; it was named '{name}'.",
            })
        if len(name) > MAX_HEADER_NAME_LENGTH:
            warnings.append({
                "code": "long_header",
                "message": f"Header of column {idx + 1} is longer than {MAX_HEADER_NAME_LENGTH} characters and was truncated.",
            })
            name = name[:MAX_HEADER_NAME_LENGTH]
        key = name.lower()
        if key in seen:
            seen[key] += 1
            new_name = f"{name}_{seen[key]}"
            warnings.append({
                "code": "duplicate_header",
                "message": f"Header '{name}' appears more than once; column {idx + 1} was renamed to '{new_name}'.",
            })
            name = new_name
            seen[name.lower()] = 1
        else:
            seen[key] = 1
        names.append(name)
    return names, warnings


@dataclass
class ReaderStats:
    records: int = 0
    blank_lines: int = 0
    lines: int = 0
    nul_bytes_replaced: int = 0
    records_with_replacement_chars: int = 0


@dataclass
class CsvRecordReader:
    """Streams (record_no, start_line, fields, has_decoding_issue) tuples from a CSV file."""

    path: Path
    codec: str
    delimiter: str
    stats: ReaderStats = field(default_factory=ReaderStats)

    def __post_init__(self) -> None:
        self._fb = None
        self._text = None
        self._pending_bad = False
        self._line_count = 0

    def __enter__(self) -> "CsvRecordReader":
        self._fb = open(self.path, "rb")
        self._text = io.TextIOWrapper(self._fb, encoding=self.codec, errors="replace", newline="")
        return self

    def __exit__(self, *exc) -> None:
        try:
            if self._text is not None:
                self._text.close()
        finally:
            self._text = None
            self._fb = None

    @property
    def bytes_read(self) -> int:
        try:
            return self._fb.tell() if self._fb is not None else 0
        except (OSError, ValueError):
            return 0

    def _lines(self) -> Iterator[str]:
        first = True
        for line in self._text:
            self._line_count += 1
            if first:
                line = line.lstrip("\ufeff")
                first = False
            if "\x00" in line:
                self.stats.nul_bytes_replaced += line.count("\x00")
                line = line.replace("\x00", "\ufffd")
            if "\ufffd" in line:
                self._pending_bad = True
            yield line

    def records(self) -> Iterator[Tuple[int, int, List[str], bool]]:
        reader = csv.reader(self._lines(), delimiter=self.delimiter, quotechar='"', doublequote=True, strict=False)
        prev_line = 0
        record_no = 0
        while True:
            start_line = prev_line + 1
            try:
                row = next(reader)
            except StopIteration:
                break
            except csv.Error as exc:
                raise InvalidUpload(
                    f"The CSV structure is broken in the record starting at line {start_line}: {exc}.",
                    code="malformed_csv",
                    hint="A quoted field is probably missing its closing quote, or a single field exceeds "
                         f"the {settings.CSV_MAX_FIELD_BYTES // 1024} KB field limit.",
                    details={"line": start_line},
                ) from exc
            prev_line = self._line_count
            bad = self._pending_bad
            self._pending_bad = False
            if not row or (len(row) == 1 and not row[0].strip()):
                self.stats.blank_lines += max(prev_line - start_line + 1, 1)
                continue
            record_no += 1
            self.stats.records = record_no
            if bad:
                self.stats.records_with_replacement_chars += 1
            yield record_no, start_line, row, bad
        self.stats.lines = self._line_count
