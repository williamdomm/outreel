"""CSV lead import (FR-A1).

The file needs a header row with ``name`` and ``website`` columns; ``email`` and ``niche`` are
optional. Header names ignore case and surrounding spaces, and a UTF-8 byte order mark (as
Excel writes) is accepted. Other columns are not stored: the store keeps public business
contact data only. A file with other header names, such as an export of an analytics tool, is
read with a mapping from our field names to its headers.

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
from collections.abc import Mapping, Sequence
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

FIELDS = (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS)
"""Every field a column can be mapped to."""

MAX_HEADERS_SHOWN = 40
"""Most header names listed in an error message."""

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
    """The file cannot be read as a lead CSV (unreadable, not UTF-8, or columns missing).

    Attributes:
        safe_message: The message without the file's own cells, for collected logs; ``None``
            when it quotes none.
    """

    def __init__(self, message: str, safe_message: str | None = None) -> None:
        """Keeps both forms of the message."""
        super().__init__(message)
        self.safe_message = safe_message


def _no_column(problem: str, header: Sequence[str], hint: str = "") -> CsvFormatError:
    """The error for a column the file lacks.

    It lists the first row, which in a file without a header is a business's contact data, so
    that list is left out of the safe message.
    """
    listed = f"Its columns are: {_header_names(header)}."
    return CsvFormatError(
        " ".join(filter(None, (problem, listed, hint))),
        safe_message=" ".join(filter(None, (problem, hint))),
    )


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


def _header_names(header: Sequence[str]) -> str:
    """The columns of a file for an error message, each quoted."""
    names = [repr(cell.strip()) for cell in header if cell.strip()]
    more = len(names) - MAX_HEADERS_SHOWN
    listed = ", ".join(names[:MAX_HEADERS_SHOWN]) or "none"
    return f"{listed} and {more} more" if more > 0 else listed


def _find_columns(path: Path, header: Sequence[str], mapping: Mapping[str, str]) -> dict[str, int]:
    """Finds the column of each field.

    Args:
        path: The file, for messages.
        header: Its header row.
        mapping: Header names by field; a field without one is found under its own name.

    Returns:
        The column number by field, for the fields the file has.

    Raises:
        CsvFormatError: A mapped header or a required column is not in the file.
    """
    columns = [column.strip().lower() for column in header]
    unknown = [name for name in mapping.values() if name.strip().lower() not in columns]
    if unknown:
        raise _no_column(f"{path} has no {' or '.join(map(repr, unknown))} column.", header)
    wanted = {name: mapping.get(name, name).strip().lower() for name in FIELDS}
    missing = [name for name in REQUIRED_COLUMNS if wanted[name] not in columns]
    if missing:
        raise _no_column(
            f"{path} has no {' or '.join(missing)} column.",
            header,
            f"Name the right one with --map {missing[0]}=HEADER.",
        )
    return {name: columns.index(column) for name, column in wanted.items() if column in columns}


def import_csv(
    path: Path, store: LeadStore, mapping: Mapping[str, str] | None = None
) -> ImportReport:
    """Imports leads from a CSV file into the store.

    The delimiter (comma, semicolon or tab) is detected from the start of the file.

    Args:
        path: The CSV file.
        store: Where the leads go.
        mapping: Header names of the file by field (`FIELDS`), for a file whose headers
            differ, e.g. ``{"website": "URL"}``. Letter case and surrounding spaces do not
            matter.

    Returns:
        The imported leads and the rows that were skipped, with reasons.

    Raises:
        CsvFormatError: The file cannot be read, is not UTF-8 text, has no header, or lacks
            a required or mapped column. Nothing is imported.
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
    index = _find_columns(path, header, mapping or {})
    used = {header[i].strip().lower() for i in index.values()}
    report = ImportReport(
        ignored_columns=[cell.strip() for cell in header if cell.strip().lower() not in used]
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
