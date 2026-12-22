"""Write the leads to a CSV file that is safe to open in a spreadsheet."""

from __future__ import annotations

import csv
from collections.abc import Mapping, Sequence
from pathlib import Path

from .store import LeadRecord, ScoreRecord

COLUMNS = (
    "id",
    "name",
    "website",
    "domain",
    "email",
    "niche",
    "state",
    "score",
    "product",
    "added",
)
"""The header row; ``leads import`` reads name, website, email and niche back."""

_FORMULA_STARTS = ("=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20")
"""First characters that make a spreadsheet read a cell as a formula, full-width ones included."""


def safe_cell(value: str) -> str:
    """Puts an apostrophe before a text that a spreadsheet would run as a formula.

    Lead data comes from lists and websites, so a business could be named
    ``=HYPERLINK(...)``. Leading whitespace and control characters do not hide the formula.
    """
    if value.startswith(("\t", "\r", "\n")) or value.lstrip().startswith(_FORMULA_STARTS):
        return f"'{value}"
    return value


def export_csv(leads: Sequence[LeadRecord], scores: Mapping[int, ScoreRecord], path: Path) -> None:
    """Writes one row per lead, replacing ``path`` only once the file is complete.

    The file is UTF-8 with a byte order mark, which Excel needs to read it as UTF-8. Every
    cell is quoted.

    Args:
        leads: The leads, in order.
        scores: Their scores by lead id.
        path: The CSV file.

    Raises:
        OSError: The file cannot be written.
    """
    part = path.with_name(f"{path.name}.part")
    try:
        with part.open("w", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file, quoting=csv.QUOTE_ALL)
            writer.writerow(COLUMNS)
            for lead in leads:
                score = scores.get(lead.id)
                row = (
                    str(lead.id),
                    lead.name,
                    lead.website,
                    lead.domain,
                    lead.email or "",
                    lead.niche or "",
                    lead.state.value,
                    str(score.score) if score is not None else "",
                    score.product if score is not None else "",
                    lead.created_at.isoformat(sep=" ", timespec="seconds"),
                )
                writer.writerow([safe_cell(cell) for cell in row])
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
