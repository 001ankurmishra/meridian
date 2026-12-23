"""Bounded CSV and XLSX parsing; source rows remain local."""

import csv
import io
import zipfile
from datetime import date, datetime
from pathlib import PurePath
from typing import Any

import openpyxl  # type: ignore[import-untyped]
from defusedxml.common import DefusedXmlException  # type: ignore[import-untyped]
from openpyxl.utils.exceptions import (  # type: ignore[import-untyped]
    InvalidFileException,
)

from meridian.intake.service import IntakeError

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
MAX_COLUMNS = 80
MAX_CELL = 2000
MAX_EXPANDED = 32 * 1024 * 1024


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date)):
        value = value.isoformat()
    result = str(value)
    if len(result) > MAX_CELL or "\x00" in result:
        raise IntakeError("A cell exceeds the size limit or contains a NUL character")
    return result


def xlsx_rows(raw: bytes) -> list[list[str]]:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if (
                len(entries) > 200
                or sum(e.file_size for e in entries) > MAX_EXPANDED
                or any(e.flag_bits & 1 for e in entries)
                or any(
                    "vbaProject" in e.filename or "externalLinks/" in e.filename
                    for e in entries
                )
            ):
                raise IntakeError(
                    "Workbook exceeds expansion limits or contains unsupported content"
                )
        workbook = openpyxl.load_workbook(
            io.BytesIO(raw), read_only=True, data_only=False, keep_links=False
        )
        try:
            if len(workbook.worksheets) != 1:
                raise IntakeError("Upload a workbook with exactly one worksheet")
            sheet = workbook.worksheets[0]
            if (sheet.max_row or 0) > MAX_ROWS + 1 or (
                sheet.max_column or 0
            ) > MAX_COLUMNS:
                raise IntakeError("Workbook exceeds the row or column limit")
            sheet.reset_dimensions()
            rows: list[list[str]] = []
            for row in sheet.iter_rows():
                if len(rows) > MAX_ROWS or len(row) > MAX_COLUMNS:
                    raise IntakeError("Workbook exceeds the row or column limit")
                if any(c.data_type in ("f", "e") for c in row):
                    raise IntakeError(
                        "Formula and error cells are unsupported; export literal values"
                    )
                rows.append([cell(c.value) for c in row])
            return rows
        finally:
            workbook.close()
    except IntakeError:
        raise
    except (
        zipfile.BadZipFile,
        InvalidFileException,
        ValueError,
        KeyError,
        OSError,
        SyntaxError,
        DefusedXmlException,
        TypeError,
        IndexError,
        OverflowError,
    ) as exc:
        raise IntakeError("Invalid XLSX workbook") from exc


def parse_file(
    filename: str, raw: bytes
) -> tuple[str, list[str], list[dict[str, str]]]:
    if not raw or len(raw) > MAX_BYTES or not filename or len(filename) > 250:
        raise IntakeError("File must be nonempty and at most 5 MiB")
    suffix = PurePath(filename).suffix.lower()
    if suffix not in (".csv", ".xlsx"):
        raise IntakeError("Only CSV and XLSX files are supported")
    if suffix == ".csv":
        try:
            reader = csv.reader(
                io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
            )
            rows: list[list[str]] = []
            for row in reader:
                if len(rows) > MAX_ROWS or len(row) > MAX_COLUMNS:
                    raise IntakeError("File exceeds the row or column limit")
                rows.append([cell(c) for c in row])
        except (UnicodeError, csv.Error) as exc:
            raise IntakeError("Invalid UTF-8 CSV file") from exc
    else:
        rows = xlsx_rows(raw)
    if len(rows) < 2 or not rows[0]:
        raise IntakeError("File requires a header and at least one data row")
    headers = rows[0]
    if any(not h.strip() or len(h) > 128 for h in headers) or len(set(headers)) != len(
        headers
    ):
        raise IntakeError(
            "Column names must be unique, nonblank and at most 128 characters"
        )
    data = []
    for number, row in enumerate(rows[1:], start=2):
        if suffix == ".xlsx" and len(row) < len(headers):
            row += [""] * (len(headers) - len(row))
        if len(row) != len(headers):
            raise IntakeError(f"Row {number}: expected {len(headers)} columns")
        if not any(c.strip() for c in row):
            raise IntakeError(f"Row {number}: empty data row")
        data.append(dict(zip(headers, row, strict=True)))
    return suffix[1:], headers, data
