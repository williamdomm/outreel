"""CSV lead import (FR-A1).

The file needs a header row with ``name`` and ``website`` columns; ``email`` and ``niche`` are
optional. Header names ignore case and surrounding spaces, and a UTF-8 byte order mark (as
Excel writes) is accepted. Other columns are not stored: the store keeps public business
contact data only.

Cells may be separated by commas, semicolons (Excel in locales with a decimal comma) or tabs.
The delimiter is detected with `csv.Sniffer` from the start of the file; when it cannot be
detected, commas are assumed.

Each row is checked with `outreel_agent.leads.LeadInput`. A row whose email address, website
domain or email domain is on the suppression list (FR-A3) is skipped as suppressed. A row
whose website domain is already in the store, or appears on an earlier row of the same file,
is a duplicate. Valid new rows are added in one transaction, so an import adds all of them or
nothing.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import ValidationError

from .leads import LeadInput
from .store import LeadRecord, LeadStore

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = ("name", "website")
"""Columns every lead CSV must have."""

OPTIONAL_COLUMNS = ("email", "niche")
"""Columns read when present."""


SNIFF_BYTES = 8192
"""How much of the file (in characters) is used to detect the delimiter."""

DELIMITERS = ",;\t"
"""The delimiters `import_csv` recognises."""


def _delimiter(text: str) -> str:
    """Detects the cell delimiter from the start of the text with `csv.Sniffer`.

    Only whole lines of the first `SNIFF_BYTES` characters are looked at, so a line cut short
    does not skew the guess. Only the delimiter is taken from the sniffed dialect; quoting
    stays Excel's (``"`` quotes, ``""`` for a quote inside a cell), because a sample without
    quotes would otherwise turn doubled quotes off for the rest of the file.

    Args:
        text: The decoded file contents.

    Returns:
        ``,``, ``;`` or a tab; ``,`` when no delimiter can be detected.
    """
    sample = text[:SNIFF_BYTES]
    if len(text) > SNIFF_BYTES and "\n" in sample:
        sample = sample[: sample.rindex("\n")]
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=DELIMITERS).delimiter
    except csv.Error:
        delimiter = ","
    logger.debug("CSV delimiter: %r", delimiter)
    return delimiter


class CsvFormatError(ValueError):
    """The file cannot be read as a lead CSV (unreadable, not UTF-8, or columns missing)."""


@dataclass(frozen=True)
class RowProblem:
    """A CSV row that was not imported.

    Attributes:
        line: Line number in the file where the row ends (the header is line 1).
        reason: Why the row was skipped.
    """

    line: int
    reason: str


@dataclass
class ImportReport:
    """What an import did.

    Attributes:
        imported: The leads added to the store.
        duplicates: Rows whose domain was already known.
        suppressed: Rows whose email address or domain is on the suppression list.
        invalid: Rows that failed validation.
        ignored_columns: Header columns that were not stored.
    """

    imported: list[LeadRecord] = field(default_factory=list)
    duplicates: list[RowProblem] = field(default_factory=list)
    suppressed: list[RowProblem] = field(default_factory=list)
    invalid: list[RowProblem] = field(default_factory=list)
    ignored_columns: list[str] = field(default_factory=list)


def _reason(error: ValidationError) -> str:
    """Formats a validation error as one line: ``field: message; …``."""
    parts = []
    for item in error.errors():
        where = ".".join(str(part) for part in item["loc"])
        message = item["msg"].removeprefix("Value error, ")
        parts.append(f"{where}: {message}" if where else message)
    return "; ".join(parts)


def import_csv(path: Path, store: LeadStore) -> ImportReport:
    """Imports leads from a CSV file into the store.

    The delimiter (comma, semicolon or tab) is detected from the start of the file.

    Args:
        path: The CSV file.
        store: Where the leads go.

    Returns:
        The imported leads and the rows that were skipped, with reasons.

    Raises:
        CsvFormatError: The file cannot be read, is not UTF-8 text, has no header, or lacks
            a required column. Nothing is imported.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CsvFormatError(f"Cannot read {path}: {exc.strerror or exc}.") from exc
    except UnicodeDecodeError as exc:
        raise CsvFormatError(f"{path} is not UTF-8 text.") from exc

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text), strict=True)
    try:
        rows = [(reader.line_num, row) for row in reader]
    except csv.Error as exc:
        raise CsvFormatError(f"{path} is not a valid CSV file: {exc}.") from exc
    lines = iter(rows)
    first = next(lines, None)
    if first is None:
        raise CsvFormatError(f"{path} is empty; expected a header row with name and website.")
    header = first[1]
    columns = [column.strip().lower() for column in header]
    missing = [column for column in REQUIRED_COLUMNS if column not in columns]
    if missing:
        raise CsvFormatError(f"{path} has no {' or '.join(missing)} column.")
    index = {
        column: columns.index(column)
        for column in (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS)
        if column in columns
    }

    report = ImportReport(
        ignored_columns=[
            header[i].strip() for i, column in enumerate(columns) if column not in index
        ]
    )
    if report.ignored_columns:
        logger.warning(
            "Not stored (only name, website, email and niche are kept): %s",
            ", ".join(report.ignored_columns),
        )

    known = store.domains()
    suppressions = store.suppressions()
    seen: dict[str, int] = {}
    new: list[LeadInput] = []
    for line, row in lines:
        if not any(cell.strip() for cell in row):
            continue
        values = {column: row[i] if i < len(row) else "" for column, i in index.items()}
        try:
            lead = LeadInput.model_validate(values)
        except ValidationError as exc:
            report.invalid.append(RowProblem(line, _reason(exc)))
            continue
        domain = lead.domain
        match = suppressions.reason(lead.email, domain)
        if match is not None:
            report.suppressed.append(RowProblem(line, f"{match} is on the suppression list"))
        elif domain in known:
            report.duplicates.append(RowProblem(line, f"{domain} is already in the store"))
        elif domain in seen:
            report.duplicates.append(RowProblem(line, f"{domain} repeats line {seen[domain]}"))
        else:
            seen[domain] = line
            new.append(lead)

    report.imported = store.add_many(new, note=f"imported from {path.name}")
    return report
