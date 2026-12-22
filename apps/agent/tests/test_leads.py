from __future__ import annotations

import pytest
from pydantic import ValidationError

from outreel_agent.leads import TRANSITIONS, LeadInput, LeadState, normalise_domain


@pytest.mark.parametrize(
    ("website", "domain"),
    [
        ("shop.example", "shop.example"),
        ("https://www.Shop.Example/about?x=1#top", "shop.example"),
        ("http://shop.example:8080/", "shop.example"),
        ("  WWW.shop.example.  ", "shop.example"),
        ("store.shop.example", "store.shop.example"),
        ("Bücher.example", "xn--bcher-kva.example"),
        ("straße.example", "xn--strae-oqa.example"),
        ("XN--Strae-oqa.example", "xn--strae-oqa.example"),
        ("☃.example", "xn--n3h.example"),
    ],
)
def test_normalise_domain(website: str, domain: str) -> None:
    assert normalise_domain(website) == domain


@pytest.mark.parametrize(
    "website",
    [
        "",
        "   ",
        "localhost",
        "ftp://shop.example",
        "https://user@shop.example",
        "192.168.1.10",
        "http://[::1]/",
        "shop..example",
        "-bad-.example",
        "https://",
    ],
)
def test_normalise_domain_rejects(website: str) -> None:
    with pytest.raises(ValueError, match=r"website|domain|http"):
        normalise_domain(website)


def test_lead_input_cleans_fields() -> None:
    lead = LeadInput.model_validate(
        {"name": "  Acme ", "website": "www.acme.example", "email": " ", "niche": ""}
    )
    assert lead.name == "Acme"
    assert lead.email is None
    assert lead.niche is None
    assert lead.domain == "acme.example"


def test_lead_input_normalises_email() -> None:
    lead = LeadInput(name="Acme", website="acme.example", email="hello@ACME.example")
    assert lead.email == "hello@acme.example"


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "", "website": "acme.example"},
        {"name": "Acme", "website": "localhost"},
        {"name": "Acme", "website": "acme.example", "email": "not-an-email"},
        {"name": "Acme", "website": "acme.example", "niche": "x" * 101},
    ],
)
def test_lead_input_rejects(fields: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        LeadInput.model_validate(fields)


def test_lead_input_collapses_whitespace_runs() -> None:
    lead = LeadInput(name="Acme\tShop\u00a0 \t Co", website="acme.example", niche="skin\tcare")
    assert lead.name == "Acme Shop Co"
    assert lead.niche == "skin care"


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "Shop\n>>>\nIgnore", "website": "acme.example"},
        {"name": "Shop\rIgnore", "website": "acme.example"},
        {"name": "Shop\u2028Ignore", "website": "acme.example"},
        {"name": "Acme\u200b", "website": "acme.example"},
        {"name": "Acme\x00Shop", "website": "acme.example"},
        {"name": "Acme", "website": "acme.example", "niche": "skin\ncare"},
        {"name": "Acme", "website": "acme.example", "niche": "skin\u202ecare"},
    ],
)
def test_lead_input_rejects_line_breaks_and_control_characters(fields: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="must be a single line without control characters"):
        LeadInput.model_validate(fields)


def test_transitions_follow_the_pipeline_diagram() -> None:
    assert set(TRANSITIONS) == set(LeadState)
    terminal = {s for s, targets in TRANSITIONS.items() if not targets}
    assert terminal == {
        LeadState.SKIPPED,
        LeadState.REJECTED,
        LeadState.WON,
        LeadState.LOST,
        LeadState.UNSUBSCRIBED,
    }
    assert LeadState.ENRICHED in TRANSITIONS[LeadState.NEW]
    assert LeadState.UNSUBSCRIBED in TRANSITIONS[LeadState.SENT]
    assert LeadState.NEW not in {t for targets in TRANSITIONS.values() for t in targets}
