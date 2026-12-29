"""Pages, languages and the protection against requests from other sites."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from outreel_agent.leads import LeadState
from outreel_agent.todo import TodoKind
from outreel_agent.triage import ReplyCategory
from outreel_llm.ledger import UsageRecord
from outreel_studio.layout import LogoCorner
from outreel_studio.platforms import Platform
from outreel_web import routes_home
from outreel_web.i18n import catalogue
from outreel_web.outreach import GROUPS

if TYPE_CHECKING:
    from apps.web.tests.conftest import Browser

SOURCE = Path(__file__).resolve().parents[1] / "src" / "outreel_web"


@pytest.mark.parametrize(
    "url",
    [
        "/",
        "/videos",
        "/videos/new",
        "/videos/trash",
        "/leads",
        "/leads/blocked",
        "/leads/numbers",
        "/settings",
    ],
)
@pytest.mark.parametrize("code", ["vi", "en"])
def test_pages_open_on_an_empty_installation(browser: Browser, url: str, code: str) -> None:
    answer = browser.get(url, headers={"accept-language": code})
    assert answer.status_code == 200
    assert f'<html lang="{code}">' in answer.text
    assert "script-src" not in answer.headers["content-security-policy"]
    assert "default-src 'self'" in answer.headers["content-security-policy"]


def test_unknown_pages_say_so(browser: Browser) -> None:
    for url in ("/nothing", "/videos/none", "/videos/lead-9", "/videos/..%2f..", "/jobs/x"):
        answer = browser.get(url)
        assert answer.status_code == 404, url
        assert "Nothing here" in answer.text
    assert browser.get("/leads/77").status_code == 400


def test_language_choice_wins_over_the_browser(browser: Browser) -> None:
    answer = browser.submit("/language", code="vi", back="/videos")
    assert answer.url.path == "/videos"
    assert "Tạo video" in answer.text
    assert browser.submit("/language", code="vi", back="//evil.example").url.host == "localhost"
    assert browser.submit("/language", code="xx").status_code == 404


@pytest.mark.parametrize(
    "headers",
    [
        {"sec-fetch-site": "cross-site"},
        {"sec-fetch-site": "same-site"},
        {"origin": "https://evil.example"},
        {"origin": "null"},
    ],
)
def test_forms_from_other_sites_are_refused(browser: Browser, headers: dict[str, str]) -> None:
    data = {"name": "A", "website": "a.example"}
    assert browser.post("/leads", data=data, headers=headers).status_code == 403
    assert "a.example" not in browser.get("/leads").text


def test_own_forms_are_accepted(browser: Browser) -> None:
    data = {"name": "A", "website": "a.example"}
    headers = {"origin": "http://localhost", "sec-fetch-site": "same-origin"}
    assert "a.example" in browser.post("/leads", data=data, headers=headers).text


def test_other_host_names_are_refused(browser: Browser) -> None:
    assert browser.get("/", headers={"host": "rebound.example"}).status_code == 400


def test_a_message_is_shown_once_and_escaped(browser: Browser) -> None:
    answer = browser.submit("/leads", name="<b>x</b>", website="not a site")
    assert 'class="notice error"' in answer.text
    assert "<b>x</b>" not in answer.text
    assert 'class="notice' not in browser.get("/leads").text


def _keys() -> set[str]:
    """The texts that templates and routes hand to ``t``."""
    found: set[str] = set()
    for path in (SOURCE / "templates").glob("*.html"):
        for quoted in re.findall(r"""\bt\(\s*("[^"]*"|'[^']*')\s*[,)]""", path.read_text("utf-8")):
            found.add(ast.literal_eval(quoted))
    for path in SOURCE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "t"
                and isinstance(node.args[0], ast.Constant)
            ):
                found.add(str(node.args[0].value))
    return found


def _names() -> set[str]:
    """The keys made from a value."""
    return {
        *(f"state:{state.value}" for state in LeadState),
        *(f"reply:{category.value}" for category in ReplyCategory),
        *(f"platform:{platform.value}" for platform in Platform),
        *(f"group:{group}" for group in GROUPS),
        *(corner.value for corner in LogoCorner),
    }


def test_every_text_is_translated() -> None:
    vietnamese = catalogue("vi")
    keys = _keys()
    assert len(keys) > 150
    missing = (keys | _names() | {kind.value for kind in TodoKind}) - set(vietnamese)
    assert not missing
    assert _names() <= set(catalogue("en"))


def test_settings_show_what_is_ready_but_never_a_key(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Path(__file__).resolve().parents[3] / "config" / "llm.toml"
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(config))
    assert "no key" in browser.get("/settings").text
    assert "No AI key yet." in browser.get("/").text
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-very-secret")
    page = browser.get("/settings").text
    assert "ready" in page
    assert "sk-very-secret" not in page
    assert "No AI key yet." not in browser.get("/").text


def test_settings_show_what_each_step_cost(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Path(__file__).resolve().parents[3] / "config" / "llm.toml"
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(config))
    records: list[UsageRecord] = []
    monkeypatch.setattr(routes_home, "read", lambda path: records)
    assert "Calls" not in browser.get("/settings").text
    for task, cost in (("lead_score", 0.01), ("lead_score", 0.02), ("video_script", 0.5)):
        records.append(UsageRecord(task=task, model="m", cost_usd=cost))
    page = browser.get("/settings").text
    row = '<td>Score a lead</td><td class="number">2</td><td class="number">$0.0300</td>'
    assert row in page
    assert page.index("$0.5000") < page.index("$0.0300")  # the most expensive first
