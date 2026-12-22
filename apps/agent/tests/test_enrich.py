"""``outreel-agent enrich`` on a fake web: what is stored, skipped and left for later."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING

import httpx2
import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.enrich import MAX_TEXT, clean_copy, clean_line, pick_email, read_site
from outreel_agent.leads import LeadInput, LeadState, SiteData
from outreel_agent.store import InvalidTransitionError, LeadStore
from outreel_studio import webpage

if TYPE_CHECKING:
    from .conftest import FakeWeb

runner = CliRunner()

PRODUCT = {
    "@type": "Product",
    "name": "Frost\x1b[31m Bottle",
    "description": "Keeps drinks cold.",
    "brand": "Frost",
    "image": "/bottle.jpg",
    "offers": {"price": "24.99", "priceCurrency": "USD"},
}
PAGE = f"""<html><head><title>Acme \n Shop</title>
<meta name="description" content="Bottles for hikers.">
<script type="application/ld+json">{json.dumps(PRODUCT)}</script></head>
<body><p>Steel bottles, ask jane.doe@acme.example.</p><img src="/other.jpg">
<footer>info@acme.example</footer></body></html>"""


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "store" / "agent.db"
    with LeadStore(path) as store:
        store.add_many(
            [
                LeadInput(name="Acme Shop", website="acme.example"),
                LeadInput(name="Bottle Co", website="https://bottle.example/", email="a@b.example"),
            ]
        )
    return path


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), *args])


def test_enrich_stores_site_data(db: Path, web: FakeWeb) -> None:
    web["https://acme.example"] = web["https://acme.example/"] = httpx2.Response(200, html=PAGE)
    result = _run(db, "enrich", "1")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        "Lead 1 (Acme Shop) enriched: 1 product, 2 photos, email info@acme.example",
        "Enriched 1, skipped 0, unreachable 0.",
    ]
    assert web.seen[0].endswith("/robots.txt")
    with LeadStore(db) as store:
        lead = store.get(1)
        assert (lead.state, lead.email) == (LeadState.ENRICHED, "info@acme.example")
        site = store.enrichment(1)
        assert store.enrichment(2) is None
        assert (store.history(1)[-1].note or "").startswith("read https://acme.example")
    assert site is not None
    assert (site.title, site.description) == ("Acme Shop", "Bottles for hikers.")
    assert site.text == "Steel bottles, ask [email]."
    assert site.products[0].name == "Frost[31m Bottle"
    assert site.products[0].price == "24.99 USD"
    assert site.products[0].image_urls == ["https://acme.example/bottle.jpg"]
    shown = _run(db, "leads", "show", "1").stdout
    assert "Site title: Acme Shop" in shown
    assert "Product: Frost[31m Bottle (Frost, 24.99 USD)" in shown

    again = _run(db, "enrich", "1")
    assert again.exit_code == 1
    assert "Lead 1 is enriched; only new leads can be enriched." in again.stderr


def test_all_new_skips_with_a_reason_and_keeps_an_imported_email(db: Path, web: FakeWeb) -> None:
    web["https://acme.example/robots.txt"] = httpx2.Response(200, text="User-agent: *\nDisallow: /")
    web["https://bottle.example/"] = httpx2.Response(
        200, html="<title>B</title>info@bottle.example"
    )
    result = _run(db, "enrich", "--all-new")
    assert result.exit_code == 0, result.output
    assert "Enriched 1, skipped 1, unreachable 0." in result.stdout
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.SKIPPED
        assert "is disallowed by https://acme.example/robots.txt" in (
            store.history(1)[-1].note or ""
        )
        assert store.get(2).email == "a@b.example"


def test_unreachable_leads_stay_new_unless_asked(db: Path, web: FakeWeb) -> None:
    for scheme in ("https", "http"):
        web[f"{scheme}://acme.example/robots.txt"] = httpx2.ConnectError("no route")
    result = _run(db, "enrich", "1")
    assert result.exit_code == 1
    assert "Lead 1 (Acme Shop) unreachable, still new:" in result.stdout
    assert "http://acme.example/robots.txt" in web.seen
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.NEW
    assert _run(db, "enrich", "1", "--skip-unreachable").exit_code == 0
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.SKIPPED


def test_suppressed_lead_is_skipped_without_a_request(db: Path, web: FakeWeb) -> None:
    with LeadStore(db) as store:
        store.suppress("acme.example")
    assert "skipped: acme.example is on the suppression list" in _run(db, "enrich", "1").stdout
    assert web.seen == []


@pytest.mark.parametrize("args", [[], ["1", "--all-new"]])
def test_id_or_all_new_is_required(db: Path, args: list[str]) -> None:
    assert _run(db, "enrich", *args).exit_code == 2


def test_unknown_lead_exits_1(db: Path, web: FakeWeb) -> None:
    result = _run(db, "enrich", "9")
    assert result.exit_code == 1
    assert "No lead with id 9." in result.stderr


@pytest.mark.parametrize(
    ("emails", "domain", "expected"),
    [
        (["jane.doe@acme.example", "info@acme.example"], "acme.example", "info@acme.example"),
        (["jane.doe@acme.example"], "acme.example", None),
        (["info@agency.example"], "acme.example", None),
        (["acme.shop@mail.example"], "acme.example", "acme.shop@mail.example"),
        (["hello@acme.example"], "shop.acme.example", "hello@acme.example"),
        (["info@bücher.example"], "xn--bcher-kva.example", "info@bücher.example"),
        (["info@strasse.example"], "xn--strae-oqa.example", None),
        (["acme@mail.example"], "acme.example", "acme@mail.example"),
        (["annabelle.smith@mail.example"], "anna.example", None),
        (["john.smith@mail.example", "john.smith@john.example"], "john.example", None),
        (["logo@2x.png", "info@@acme.example"], "acme.example", None),
    ],
)
def test_pick_email(emails: list[str], domain: str, expected: str | None) -> None:
    assert pick_email(emails, domain) == expected


def test_text_is_cut(web: FakeWeb) -> None:
    web["https://acme.example/"] = httpx2.Response(200, html=f"<p>{'word ' * 5000}</p>")
    with webpage.open_client(httpx2.MockTransport(web.handle), honour_robots=True) as client:
        site = read_site("https://acme.example/", "acme.example", client)
    assert len(site.text) <= MAX_TEXT
    assert clean_line("a\u200b b\n c", 4) == "a b "


def test_addresses_and_broken_emoji_are_removed_everywhere(db: Path, web: FakeWeb) -> None:
    """In every text field; half an emoji cannot be printed or stored as UTF-8."""
    address = "jane.doe@acme.example"
    product = PRODUCT | {
        "name": f"Bottle \ud83d {address}",
        "description": f"ask {address}",
        "brand": f"Frost {address}",
        "image": ["/half\ud83d.jpg", "/bottle.jpg"],
        "offers": {"price": f"9 {address}", "priceCurrency": "USD"},
    }
    html = (
        f"<title>Acme {address}</title><meta name='description' content='Mail {address}'>"
        f"<script type='application/ld+json'>{json.dumps(product)}</script><p>Hi {address}</p>"
    )
    web["https://acme.example"] = web["https://acme.example/"] = httpx2.Response(200, html=html)
    assert _run(db, "enrich", "1").exit_code == 0
    with LeadStore(db) as store:
        site = store.enrichment(1)
    assert site is not None
    assert "jane.doe" not in repr(site)
    assert site.title == "Acme [email]"
    assert site.products[0].name == "Bottle [email]"
    assert site.products[0].image_urls == ["https://acme.example/bottle.jpg"]
    assert _run(db, "leads", "show", "1").exit_code == 0
    assert clean_copy(f"{'x' * 5} {address}", 12) == "xxxxx [email"


def test_store_enrich_is_atomic(store: LeadStore) -> None:
    store.add_many([LeadInput(name="A", website="a.example")])
    store.enrich(1, SiteData(url="https://a.example/"))
    with pytest.raises(InvalidTransitionError):
        store.enrich(1, SiteData(url="https://b.example/"))
    site = store.enrichment(1)
    assert site is not None
    assert site.url == "https://a.example/"
    assert len(store.history(1)) == 2


def test_store_from_0_4_0_is_upgraded_in_place(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    old = sqlite3.connect(path)
    old.executescript((Path(__file__).parent / "agent_0_4_0.sql").read_text(encoding="utf-8"))
    old.close()
    with LeadStore(path) as store:
        assert [(lead.name, lead.state) for lead in store.leads()] == [
            ("Acme Shop", LeadState.DRAFTED),
            ("Bottle Co", LeadState.NEW),
        ]
        assert store.drafts()[0].subject == "Hello"
        assert [entry.note for entry in store.history(1)] == ["imported", "draft 1 written"]
        assert store.suppressions().emails == {"stop@other.example"}
        store.enrich(2, SiteData(url="https://bottle.example/", email="info@bottle.example"))
        assert store.get(2).email == "info@bottle.example"


def test_store_corrects_domains_of_older_versions(tmp_path: Path) -> None:
    """Up to 0.5.0, straße.example was stored under the domain strasse.example."""
    path = tmp_path / "agent.db"
    with sqlite3.connect(path) as old:
        old.executescript((Path(__file__).parent / "agent_0_4_0.sql").read_text(encoding="utf-8"))
        old.executemany(
            "INSERT INTO leads VALUES (?, 'S', ?, ?, NULL, NULL, 'new', '2026-12-22 11:00:00')",
            [
                (3, "https://straße.example/", "strasse.example"),
                (4, "βόλος.example", "xn--nxasmq6b.example"),
                (5, "https://xn--nxasmm1c.example/", "xn--nxasmm1c.example"),
                (6, "bücher.example", "xn--bcher-kva.example"),
            ],
        )
    old.close()
    for _ in range(2):
        with LeadStore(path) as store:
            assert [lead.domain for lead in store.leads()] == [
                "acme.example",
                "bottle.example",
                "xn--strae-oqa.example",
                "xn--nxasmq6b.example",  # lead 5 has the right one already
                "xn--nxasmm1c.example",
                "xn--bcher-kva.example",
            ]
            assert [entry.note for entry in store.history(1)] == ["imported", "draft 1 written"]
