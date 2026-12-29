"""Working a lead from the browser, from import to client."""

from __future__ import annotations

import csv
import email
import re
from datetime import timedelta
from io import StringIO
from pathlib import Path

import pytest
from apps.web.tests.conftest import Browser

from outreel_agent.drafts import IntroDraft, Message, Sender, render_message
from outreel_agent.leads import LeadInput, LeadState, SiteData, SiteProduct
from outreel_agent.score import LeadScore
from outreel_agent.store import LeadRecord, LeadStore
from outreel_agent.triage import ReplyCategory, ReplyTriage
from outreel_llm.ledger import today
from outreel_studio.webpage import FetchError
from outreel_web import outreach, routes_leads
from outreel_web.outreach import open_store


@pytest.fixture(autouse=True)
def sender(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Main St")
    monkeypatch.setenv("OUTREEL_SENDER_EMAIL", "me@studio.example")


@pytest.fixture
def lead(browser: Browser) -> str:
    """A new lead; returns the URL of its page."""
    form = {"website": "pots.example", "email": "hi@pots.example", "niche": "home"}
    answer = browser.submit("/leads", name="Pots", **form)
    assert "Lead added." in answer.text
    return "/leads/1"


@pytest.fixture
def qualified(browser: Browser, lead: str, monkeypatch: pytest.MonkeyPatch) -> str:
    site = SiteData(url="https://pots.example/", products=[SiteProduct(name="Tea pot")])
    monkeypatch.setattr(outreach, "read_site", lambda *args: site)
    browser.submit(f"{lead}/read")
    assert browser.finish("lead:1").error is None
    answer = browser.submit("/leads/check")
    assert "1 fit, 0 left out." in answer.text
    return lead


@pytest.fixture
def demoed(browser: Browser, qualified: str, photo: bytes, monkeypatch: pytest.MonkeyPatch) -> str:
    """A lead whose demo was made by hand, without a model."""

    def render(folder: Path) -> tuple[Path, str]:
        (folder / "video.mp4").write_bytes(b"film")
        return folder / "video.mp4", "Tea pot"

    monkeypatch.setattr(outreach, "render_demo", render)
    browser.submit(f"{qualified}/demo", product="Tea pot")
    browser.finish("lead:1")
    assert "No usable photos were found." in browser.get(qualified).text
    demo = "/videos/lead-1"
    browser.post(f"{demo}/photos", files={"photos": ("a.jpg", photo)})
    browser.submit(f"{demo}/script/new")
    form = {"text": "Look.", "headline": "", "image": "0", "rate": "+0%", "then": "render"}
    browser.submit(f"{demo}/script", voice="en-US-AvaMultilingualNeural", **form)
    assert browser.finish("lead:1").error is None
    assert state() is LeadState.DEMOED
    return qualified


def state() -> LeadState:
    with open_store() as store:
        return store.get(1).state


def draft_by_hand(browser: Browser, url: str) -> None:
    answer = browser.submit(
        f"{url}/draft/by-hand", subject="A video", opening="Hi,", text="Nice pots.\r\nSee this."
    )
    assert "Draft saved." in answer.text


def test_import(browser: Browser) -> None:
    csv = b"name,website,email\nA,a.example,a@a.example\nB,not a site,\nA,www.a.example,\n"
    answer = browser.post("/leads/import", files={"file": ("shops.csv", csv)})
    assert "Added 1." in answer.text
    assert "Line 3" in answer.text
    assert "a.example" in answer.text
    bad = browser.post("/leads/import", files={"file": ("x.csv", b"\xff\xfe\x00")})
    assert 'class="notice error"' in bad.text


def test_list_filters(browser: Browser, lead: str) -> None:
    assert "Pots" in browser.get("/leads?q=pots").text
    assert "No lead matches." in browser.get("/leads?q=zebra").text
    assert "No lead matches." in browser.get("/leads?group=closed").text
    assert "Pots" in browser.get("/leads?group=research").text


def test_from_demo_to_client(browser: Browser, demoed: str) -> None:
    draft_by_hand(browser, demoed)
    page = browser.get(demoed).text
    assert "Sent by Studio, 1 Main St" in page
    refused = browser.submit(f"{demoed}/draft/1", subject="S", body="Mine", then="approve")
    assert refused.status_code == 422
    assert "Mine" in refused.text  # what was typed is kept
    assert state() is LeadState.DRAFTED
    with open_store() as store:
        body = store.drafts()[0].body
    body = body.replace("Nice pots.", "Lovely pots.").replace("\n", "\r\n")
    browser.submit(f"{demoed}/draft/1", subject="A film", body=body, then="approve")
    assert state() is LeadState.APPROVED
    message = email.message_from_bytes(browser.get(f"{demoed}/message.eml").content)
    assert message["To"] == "hi@pots.example"
    assert message["Subject"] == "A film"
    text, film = list(message.walk())[1:]
    assert "Lovely pots." in str(text.get_payload())
    assert film.get_payload(decode=True) == b"film"
    for step in ("sent", "replied", "won"):
        browser.submit(f"{demoed}/move", to=step)
        assert state() == step
        assert browser.get(demoed).status_code == 200
    assert "Tea pot" in browser.get(demoed).text


def test_steps_cannot_be_skipped(browser: Browser, lead: str) -> None:
    for step in ("sent", "won", "approved", "nonsense"):
        assert 'class="notice error"' in browser.submit(f"{lead}/move", to=step).text
    assert state() is LeadState.NEW
    assert browser.get(f"{lead}/message.eml").status_code == 400


def test_reject(browser: Browser, demoed: str) -> None:
    draft_by_hand(browser, demoed)
    form = {"subject": "-", "body": "-", "then": "reject", "reason": "no"}
    assert "Rejected." in browser.submit(f"{demoed}/draft/1", **form).text
    assert state() is LeadState.REJECTED


def test_notes_are_kept_in_the_history(browser: Browser, demoed: str) -> None:
    draft_by_hand(browser, demoed)
    assert 'name="reason"' in browser.get(demoed).text
    with open_store() as store:
        store.approve_draft(1)
        store.mark_sent(1, cap=5)
    assert 'name="note"' in browser.get(demoed).text
    browser.submit(f"{demoed}/move", to="replied", note=" wants two films ")
    browser.submit(f"{demoed}/move", to="won", note="")
    page = browser.get(demoed).text
    assert "<small>wants two films</small>" in page


def test_with_ai(browser: Browser, qualified: str, monkeypatch: pytest.MonkeyPatch) -> None:
    score = LeadScore(score=81, reason="Good photos", product="Tea pot")
    monkeypatch.setattr(outreach, "score_lead", lambda lead, site: score)
    browser.submit("/leads/score")
    assert browser.finish("leads").error is None
    assert "Good photos" in browser.get(qualified).text
    assert "81" in browser.get("/leads").text


def test_reply_is_sorted_and_not_stored(
    browser: Browser, demoed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft_by_hand(browser, demoed)
    with open_store() as store:
        store.approve_draft(1)
        store.mark_sent(1, cap=5)
    result = ReplyTriage(
        category=ReplyCategory.INTERESTED, summary="Wants a price", answer="It is $50."
    )
    monkeypatch.setattr(outreach, "triage_reply", lambda lead, text: result)
    browser.submit(f"{demoed}/reply", reply="Secret words, how much?")
    assert browser.finish("lead:1").error is None
    page = browser.get(demoed).text
    assert "Wants a price" in page
    assert "It is $50." in page
    assert "Secret words" not in page
    assert state() is LeadState.REPLIED


def test_an_opt_out_is_honoured_without_ai(browser: Browser, demoed: str) -> None:
    draft_by_hand(browser, demoed)
    with open_store() as store:
        store.approve_draft(1)
        store.mark_sent(1, cap=5)
    browser.submit(f"{demoed}/reply", reply="Unsubscribe")
    assert browser.finish("lead:1").error is None
    assert state() is LeadState.UNSUBSCRIBED
    assert "They asked not to be contacted." in browser.get(demoed).text
    assert "hi@pots.example" in browser.get("/leads/blocked").text


def test_blocked_leads_get_no_work(browser: Browser, qualified: str) -> None:
    browser.submit(f"{qualified}/block")
    page = browser.get(qualified).text
    assert "This business is on the do-not-contact list." in page
    assert "Prepare the demo" not in page
    browser.submit(f"{qualified}/demo", product="Tea pot")
    assert browser.finish("lead:1").error is not None
    answer = browser.submit("/leads", name="Pots 2", website="shop.pots.example", email="")
    assert answer.status_code == 200
    browser.submit("/leads/blocked", value="other.example", reason="asked")
    assert "other.example" in browser.get("/leads/blocked").text


def test_email_and_reopen(browser: Browser, lead: str, monkeypatch: pytest.MonkeyPatch) -> None:
    browser.submit(f"{lead}/email", email="new@pots.example")
    assert "new@pots.example" in browser.get(lead).text

    def unreachable(*args: object) -> SiteData:
        raise FetchError("no such page")

    monkeypatch.setattr(outreach, "read_site", unreachable)
    browser.submit("/leads/read")
    browser.finish("leads")
    assert state() is LeadState.SKIPPED
    assert "no such page" in browser.get(lead).text
    browser.submit(f"{lead}/reopen", reason="site is back")
    assert state() is not LeadState.SKIPPED


def test_a_draft_needs_a_sender(
    browser: Browser, demoed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OUTREEL_SENDER_NAME")
    assert "Set your name and postal address first" in browser.get(demoed).text
    form = {"subject": "A", "opening": "Hi", "text": "One.\nTwo."}
    assert 'class="notice error"' in browser.submit(f"{demoed}/draft/by-hand", **form).text


def test_ai_draft(browser: Browser, demoed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    parts = IntroDraft(subject="Pots film", opening_line="Hi,", sentences=["One.", "Two."])

    def fake(lead: LeadRecord, signed: Sender, demo: Path | None, **options: object) -> Message:
        return render_message(lead, parts, signed, has_demo=demo is not None)

    monkeypatch.setattr(outreach, "draft_intro", fake)
    browser.submit(f"{demoed}/draft")
    assert browser.finish("lead:1").error is None
    assert "Pots film" in browser.get(demoed).text


def test_export(browser: Browser, qualified: str) -> None:
    browser.submit("/leads", name="=HYPERLINK(1)", website="b.example")
    assert "/leads/export.csv" in browser.get("/leads").text
    answer = browser.get("/leads/export.csv")
    assert "attachment" in answer.headers["content-disposition"]
    rows = list(csv.DictReader(StringIO(answer.content.decode("utf-8-sig"))))
    assert [(row["name"], row["state"]) for row in rows] == [
        ("Pots", "qualified"),
        ("'=HYPERLINK(1)", "new"),  # a spreadsheet must not run it
    ]


def test_a_long_list_has_pages(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routes_leads, "PER_PAGE", 2)
    for number in range(5):
        browser.submit("/leads", name=f"Shop {number}", website=f"s{number}.example", niche="tea")
    first = browser.get("/leads?q=tea").text
    assert "Page 1 of 3, 5 leads" in first
    assert 'rel="next" href="/leads?q=tea&amp;page=2"' in first
    assert 'rel="prev"' not in first
    last = browser.get("/leads?q=tea&page=99").text  # leads may have gone meanwhile
    assert "Page 3 of 3" in last
    assert "Shop 0" in last
    assert "Shop 4" not in last
    assert 'class="pages"' not in browser.get("/leads?q=s1.example").text


def test_import_with_other_column_names(browser: Browser) -> None:
    csv = "Cửa hàng;URL;Ngành\nGốm Mây;gom.example;gốm\n".encode()
    upload = {"file": ("shops.csv", csv)}
    data = {"name": "Cửa hàng", "website": " url ", "niche": "Ngành"}
    assert "Added 1." in browser.post("/leads/import", files=upload, data=data).text
    page = browser.get("/leads").text
    assert "Gốm Mây" in page
    assert "gốm" in page
    refused = browser.post("/leads/import", files=upload, data={"name": "Shop"}).text
    assert "shops.csv has no" in refused


def test_numbers(browser: Browser, qualified: str, monkeypatch: pytest.MonkeyPatch) -> None:
    browser.submit("/leads", name="Cups", website="cups.example")
    page = " ".join(browser.get("/leads/numbers").text.split())
    assert '<td class="number">2</td> <td class="number">1 <small>50%</small></td>' in page
    assert "/leads/numbers" in browser.get("/leads").text
    week = browser.get("/leads/numbers?days=7").text
    assert 'href="/leads/numbers?days=7" aria-current="page"' in week
    assert "50%" in week
    later = today() + timedelta(days=60)
    monkeypatch.setattr(routes_leads, "today", lambda: later)
    assert "No numbers for this period yet." in browser.get("/leads/numbers?days=30").text


def test_the_next_waiting_lead_is_one_click_away(browser: Browser, demoed: str) -> None:
    assert "Next waiting" not in browser.get(demoed).text  # only this one waits
    browser.submit("/leads", name="Cups", website="cups.example")
    page = browser.get("/leads/2").text
    assert 'href="/leads/1">Next waiting: Pots (1 in all)' in page


def test_home_leads_to_the_rest_of_a_long_queue(browser: Browser) -> None:
    with open_store() as store:
        for number in range(8):
            lead = store.add_many([LeadInput(name=f"S{number}", website=f"s{number}.example")])[0]
            for step in ("enriched", "qualified", "demoed", "drafted", "approved", "sent"):
                store.transition(lead.id, LeadState(step))
            store.transition(lead.id, LeadState.REPLIED)
    page = browser.get("/").text
    assert '<a href="/leads?group=replied">And 2 more.</a>' in page


def test_enter_saves_and_does_not_approve(browser: Browser, demoed: str) -> None:
    """A browser uses the first submit button of a form when Enter is pressed in a field."""
    draft_by_hand(browser, demoed)
    for url in (demoed, "/videos/lead-1"):
        first = re.search(r'<button[^>]* name="then" value="(\w+)"', browser.get(url).text)
        assert first is not None
        assert first[1] == "save"


def test_backup(browser: Browser, tmp_path: Path) -> None:
    assert browser.get("/settings/leads.db").status_code == 400
    assert "/settings/leads.db" not in browser.get("/settings").text
    browser.submit("/leads", name="Pots", website="pots.example")
    assert "/settings/leads.db" in browser.get("/settings").text
    answer = browser.get("/settings/leads.db")
    assert "outreel-leads-" in answer.headers["content-disposition"]
    copy = tmp_path / "copy.db"
    copy.write_bytes(answer.content)
    with LeadStore(copy) as store:
        assert [lead.name for lead in store.leads()] == ["Pots"]
