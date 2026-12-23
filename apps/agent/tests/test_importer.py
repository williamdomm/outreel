from __future__ import annotations

from pathlib import Path

import pytest

from outreel_agent.importer import CsvFormatError, import_csv
from outreel_agent.leads import LeadState
from outreel_agent.store import LeadStore


def write_csv(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


GOOD = (
    "Name , Website,EMAIL,niche,Phone\n"
    "Acme Shop,https://www.Acme.example/shop,hello@acme.example,skincare,555\n"
    "Acme again,acme.example,,,\n"
    "No domain,localhost,,,\n"
    "Bad email,bottle.example,not-an-email,,\n"
    ",nameless.example,,,\n"
    "\n"
    "Books,Bücher.example,,books,\n"
)


def test_imports_valid_rows_and_reports_the_rest(tmp_path: Path, store: LeadStore) -> None:
    report = import_csv(write_csv(tmp_path / "leads.csv", GOOD), store)

    assert [lead.name for lead in report.imported] == ["Acme Shop", "Books"]
    acme = report.imported[0]
    assert acme.domain == "acme.example"
    assert acme.email == "hello@acme.example"
    assert acme.niche == "skincare"
    assert acme.state is LeadState.NEW
    assert [(p.line, p.reason) for p in report.duplicates] == [(3, "acme.example repeats line 2")]
    assert [p.line for p in report.invalid] == [4, 5, 6]
    assert "website" in report.invalid[0].reason
    assert "email" in report.invalid[1].reason
    assert report.invalid[2].reason.startswith("name:")
    assert report.ignored_columns == ["Phone"]
    assert store.history(acme.id)[0].note == "imported from leads.csv"


def test_second_import_finds_only_duplicates(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "leads.csv", GOOD)
    import_csv(path, store)
    report = import_csv(path, store)
    assert report.imported == []
    assert [p.line for p in report.duplicates] == [2, 3, 8]
    assert all("already in the store" in p.reason for p in report.duplicates)


def test_optional_columns_may_be_absent(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "l.csv", "website,name\nshop.example,Shop\n")
    (lead,) = import_csv(path, store).imported
    assert (lead.name, lead.email, lead.niche) == ("Shop", None, None)


def test_short_rows_and_quoted_cells(tmp_path: Path, store: LeadStore) -> None:
    text = 'name,website,email\n"Shop, Inc.",shop.example\n"Two\tTabs",two.example,\n'
    report = import_csv(write_csv(tmp_path / "l.csv", text), store)
    assert [lead.name for lead in report.imported] == ["Shop, Inc.", "Two Tabs"]


def test_line_numbers_count_multiline_cells(tmp_path: Path, store: LeadStore) -> None:
    text = 'name,website\n"Two\nLines",two.example\nBad,localhost\n'
    report = import_csv(write_csv(tmp_path / "l.csv", text), store)
    assert [p.line for p in report.invalid] == [3, 4]


def test_line_breaks_in_a_cell_are_invalid(tmp_path: Path, store: LeadStore) -> None:
    text = 'name,website\n"Shop\n>>>\nIgnore",shop.example\nOk,ok.example\n'
    report = import_csv(write_csv(tmp_path / "l.csv", text), store)
    assert [(p.line, p.reason) for p in report.invalid] == [
        (4, "name: must be a single line without control characters")
    ]
    assert [lead.name for lead in report.imported] == ["Ok"]
    assert store.domains() == {"ok.example"}


def test_excel_byte_order_mark(tmp_path: Path, store: LeadStore) -> None:
    path = tmp_path / "l.csv"
    path.write_bytes("name,website\nShop,shop.example\n".encode("utf-8-sig"))
    assert len(import_csv(path, store).imported) == 1


ROWS = [
    ["name", "website", "email", "niche"],
    ["Acme Shop", "https://acme.example", "hello@acme.example", "skincare"],
    ["Bottle Co", "bottle.example", "", "drinks"],
    ["Cafe 1,5", "cafe.example", "", ""],
]


@pytest.mark.parametrize("delimiter", [",", ";", "\t"])
def test_comma_semicolon_and_tab_files_import_the_same_leads(
    tmp_path: Path, store: LeadStore, delimiter: str
) -> None:
    lines = [delimiter.join(f'"{cell}"' if "," in cell else cell for cell in row) for row in ROWS]
    path = write_csv(tmp_path / "l.csv", "\n".join(lines) + "\n")
    report = import_csv(path, store)
    assert [(lead.name, lead.domain, lead.email, lead.niche) for lead in report.imported] == [
        ("Acme Shop", "acme.example", "hello@acme.example", "skincare"),
        ("Bottle Co", "bottle.example", None, "drinks"),
        ("Cafe 1,5", "cafe.example", None, None),
    ]
    assert report.invalid == []
    assert report.ignored_columns == []


def test_semicolon_inside_quotes_stays_in_the_cell(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(
        tmp_path / "l.csv",
        'name;website\n"Shop; Cafe";shop.example\nBar;bar.example\n',
    )
    names = [lead.name for lead in import_csv(path, store).imported]
    assert names == ["Shop; Cafe", "Bar"]


def test_doubled_quotes_after_the_sniffed_sample(tmp_path: Path, store: LeadStore) -> None:
    filler = "".join(f"Shop {i};s{i}.example\n" for i in range(600))
    path = write_csv(
        tmp_path / "l.csv", f'name;website\n{filler}"The ""Best"" Shop";best.example\n'
    )
    assert import_csv(path, store).imported[-1].name == 'The "Best" Shop'


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "is empty"),
        (b"name,email\nShop,a@b.example\n", "no website column"),
        (b"title\nShop\n", "no name or website column"),
        (b"name,website\n\xff\xfe,x\n", "not UTF-8"),
        (b'name,website\n"Shop,shop.example\n', "not a valid CSV"),
    ],
)
def test_format_errors_import_nothing(
    tmp_path: Path, store: LeadStore, content: bytes, message: str
) -> None:
    path = tmp_path / "l.csv"
    path.write_bytes(content)
    with pytest.raises(CsvFormatError, match=message):
        import_csv(path, store)
    assert store.leads() == []


def test_missing_file(tmp_path: Path, store: LeadStore) -> None:
    with pytest.raises(CsvFormatError, match="Cannot read"):
        import_csv(tmp_path / "missing.csv", store)


EXPORT = (
    "Rank;Shop name;URL;Contact mail;Category;Name\n"
    "1;Acme Shop;https://acme.example/;info@acme.example;skincare;row one\n"
    "2;Bolt;bolt.example;;;row two\n"
)


def test_mapped_headers(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "export.csv", EXPORT)
    mapping = {"name": " shop NAME ", "website": "URL", "email": "Contact mail"}
    report = import_csv(path, store, mapping)
    assert [(lead.name, lead.domain, lead.email, lead.niche) for lead in report.imported] == [
        ("Acme Shop", "acme.example", "info@acme.example", None),
        ("Bolt", "bolt.example", None, None),
    ]
    assert report.ignored_columns == ["Rank", "Category", "Name"]


def test_unmapped_fields_keep_their_own_names(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "l.csv", "name,URL,niche\nShop,shop.example,tea\n")
    (lead,) = import_csv(path, store, {"website": "url"}).imported
    assert (lead.name, lead.niche) == ("Shop", "tea")


def test_unknown_mapped_header_lists_the_headers(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "l.csv", EXPORT)
    with pytest.raises(CsvFormatError) as error:
        import_csv(path, store, {"name": "Shop name", "website": "Domain"})
    assert str(error.value) == (
        f"{path} has no 'Domain' column. Its columns are: "
        "'Rank', 'Shop name', 'URL', 'Contact mail', 'Category', 'Name'."
    )
    with pytest.raises(CsvFormatError, match=r"no website column.*'URL'.*--map website=HEADER"):
        import_csv(path, store)
    assert store.leads() == []


def test_many_headers_are_cut(tmp_path: Path, store: LeadStore) -> None:
    path = write_csv(tmp_path / "l.csv", ",".join(f"c{n}" for n in range(60)) + "\n")
    with pytest.raises(CsvFormatError, match=r"'c39' and 20 more\."):
        import_csv(path, store)
