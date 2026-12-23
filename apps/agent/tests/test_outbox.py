"""``outreel-agent export``: the message files, refusals and header safety."""

from __future__ import annotations

from email import message_from_bytes
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

import pytest
from pydantic import ValidationError
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.outbox import ExportError, MailSender, build_message
from outreel_agent.store import LeadStore

runner = CliRunner()

SENDER = MailSender(name="Démo Studio", address="1 Example Street, Town", email="hi@studio.example")
BODY = (
    "Hi Acme,\n\nNice bottles.\n\nDémo Studio\n\n--\n"
    "Sent by Démo Studio, 1 Example Street, Town.\n"
    "To stop getting emails from me: %UNSUBSCRIBE_URL%\n"
)


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setenv("OUTREEL_SENDER_NAME", SENDER.name)
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", SENDER.address)
    monkeypatch.setenv("OUTREEL_SENDER_EMAIL", SENDER.email)


def approve(
    store: LeadStore,
    name: str = "acme",
    *,
    email: str | None = "",
    subject: str = "A vidéo for Acme",
    body: str = BODY,
    demo: Path | None = None,
) -> int:
    """Adds a lead with an approved draft; returns the lead's id."""
    address = f"info@{name}.example" if email == "" else email
    [lead] = store.add_many([LeadInput(name=name, website=f"{name}.example", email=address)])
    draft = store.add_draft(
        lead.id, subject=subject, body=body, demo_path=str(demo) if demo else None
    )
    store.approve_draft(draft.id)
    return lead.id


def read(path: Path) -> EmailMessage:
    message = message_from_bytes(path.read_bytes(), policy=SMTP)
    assert isinstance(message, EmailMessage)
    return message


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), *args])


def test_export_writes_a_complete_message(store: LeadStore, tmp_path: Path) -> None:
    demo = tmp_path / "video.mp4"
    demo.write_bytes(b"\x00video")
    approve(store, demo=demo)
    out = tmp_path / "a" / "outbox"
    result = _run(store, "export", str(out))
    assert result.exit_code == 0, result.output
    path = out / "lead-1-acme.example.eml"
    assert result.stdout.splitlines() == [
        f"Message: {path}",
        "Exported 1, already there 0, not exported 0. Nothing sent.",
    ]
    assert [p.name for p in out.iterdir()] == [path.name]
    message = read(path)
    assert not message.defects
    assert message["From"].addresses[0].display_name == "Démo Studio"
    assert message["From"].addresses[0].addr_spec == "hi@studio.example"
    assert message["To"] == "info@acme.example"
    assert message["Subject"] == "A vidéo for Acme"
    assert message["Date"].datetime is not None
    assert message["Message-ID"].endswith("@studio.example>")
    assert message["List-Unsubscribe"] == "<mailto:hi@studio.example?subject=unsubscribe>"
    body = message.get_body(("plain",))
    assert body is not None
    text = body.get_content()
    assert "Sent by Démo Studio, 1 Example Street, Town." in text
    assert 'from me: reply "unsubscribe" or write to hi@studio.example' in text
    assert "%UNSUBSCRIBE_URL%" not in text
    [video] = message.iter_attachments()
    assert video.get_content_type() == "video/mp4"
    assert video.get_filename() == "video.mp4"
    assert video.get_content() == b"\x00video"
    assert store.get(1).state is LeadState.APPROVED


def test_existing_files_are_kept_unless_forced(store: LeadStore, tmp_path: Path) -> None:
    approve(store)
    _run(store, "export", str(tmp_path / "out"))
    path = tmp_path / "out" / "lead-1-acme.example.eml"
    path.write_text("mine", encoding="utf-8")
    assert "Exported 0, already there 1" in _run(store, "export", str(tmp_path / "out")).stdout
    assert path.read_text(encoding="utf-8") == "mine"
    assert "Exported 1," in _run(store, "export", "--force", str(tmp_path / "out")).stdout
    assert read(path)["To"] == "info@acme.example"


def test_exported_file_for_a_corrected_address_is_named(store: LeadStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    approve(store, email="info@bücher.example")
    _run(store, "export", str(out))
    path = out / "lead-1-acme.example.eml"
    assert "Do not send" not in _run(store, "export", str(out)).stdout
    store.set_email(1, "sales@acme.example")
    assert f"Do not send {path}: lead 1 has another" in _run(store, "export", str(out)).stdout
    assert read(path)["To"] == "info@xn--bcher-kva.example"
    assert "Do not send" not in _run(store, "export", "--force", str(out)).stdout
    assert read(path)["To"] == "sales@acme.example"


@pytest.mark.parametrize("force", [(), ("--force",)])
@pytest.mark.parametrize("why", ["daily cap", "no demo", "held back", "not ASCII"])
def test_file_for_a_corrected_address_is_named_when_nothing_is_written(
    store: LeadStore,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    why: str,
    force: tuple[str, ...],
) -> None:
    out, demo = tmp_path / "out", tmp_path / "video.mp4"
    demo.write_bytes(b"video")
    approve(store, "first")
    approve(store, demo=demo)
    _run(store, "export", str(out))
    store.set_email(2, "jürgen@acme.example" if why == "not ASCII" else "new@acme.example")
    if why == "daily cap":
        store.transition(1, LeadState.SENT)
    if why in ("daily cap", "held back"):
        monkeypatch.setenv("OUTREEL_DAILY_SEND_CAP", "1")
    if why == "no demo":
        demo.unlink()
    result = _run(store, "export", *force, str(out))
    assert result.exit_code == (1 if why == "daily cap" else 0), result.output
    path = out / "lead-2-acme.example.eml"
    assert result.stdout.count(f"Do not send {path}: lead 2 has another email address now.") == 1
    assert "first" not in "".join(x for x in result.stdout.splitlines() if "Do not send" in x)
    assert read(path)["To"] == "info@acme.example"


def test_only_approved_unsuppressed_leads_are_exported(store: LeadStore, tmp_path: Path) -> None:
    out = tmp_path / "out"
    for name in ("acme", "sent", "gone"):
        approve(store, name)
    _run(store, "export", str(out))
    store.transition(2, LeadState.SENT)
    store.unsubscribe("gone.example")
    store.suppress("info@acme.example")
    approve(store, "nomail", email=None)
    approve(store, "lost-demo", demo=tmp_path / "gone.mp4")
    result = _run(store, "export", str(out))
    assert result.exit_code == 0, result.output
    assert f"Delete {out / 'lead-1-acme.example.eml'}: lead 1 is on the supp" in result.stdout
    assert f"Delete {out / 'lead-2-sent.example.eml'}: lead 2 is sent." in result.stdout
    assert "Lead 1 (acme) not exported: info@acme.example is on the suppression" in result.stdout
    assert "Lead 4 (nomail) not exported: the lead has no email address" in result.stdout
    assert "Lead 5 (lost-demo) not exported: cannot read the demo" in result.stdout
    assert result.stdout.endswith("Exported 0, already there 0, not exported 3. Nothing sent.\n")


@pytest.mark.parametrize(
    "subject", ["Hi\r\nBcc: all@list.example", "Hi\nX: y", "Hi\x00", "Hi\u2028Bcc: a@b.example"]
)
def test_header_injection_is_refused(store: LeadStore, subject: str) -> None:
    approve(store, subject=subject)
    with pytest.raises(ExportError, match="subject holds a line break or control"):
        build_message(store.approved_drafts()[0], SENDER)


@pytest.mark.parametrize("email", ["a@b.example\nBcc: c@d.example", "a@b.example, c@d.example", ""])
def test_bad_sender_address_is_refused(email: str) -> None:
    with pytest.raises(ValidationError):
        MailSender(name="Studio", address="1 Street", email=email)


def test_drafts_without_the_required_lines_are_refused(store: LeadStore) -> None:
    approve(store, "a", body="Hello")
    approve(store, "b", body=BODY.replace("1 Example Street", "2 Old Road"))
    bare, moved = store.approved_drafts()
    with pytest.raises(ExportError, match=r"sender line .* missing"):
        build_message(bare, SENDER)
    with pytest.raises(ExportError, match="another sender name or postal address"):
        build_message(moved, SENDER)


def test_long_addresses_stay_readable(store: LeadStore) -> None:
    approve(store, email=f"info@{'a' * 60}.example", subject="Wörd " * 30)
    sender = MailSender(
        name=SENDER.name, address=SENDER.address, email=f"{'hi+x' * 12}@{'s' * 60}.example"
    )
    raw = build_message(store.approved_drafts()[0], sender).as_bytes()
    line = next(line for line in raw.split(b"\r\n") if line.startswith(b"List-Unsubscribe"))
    assert line == b"List-Unsubscribe: " + sender.list_unsubscribe.encode()
    assert b"%2B" in line
    assert max(map(len, raw.split(b"\r\n"))) < 998
    assert b"\n" not in raw.replace(b"\r\n", b"")


@pytest.mark.parametrize(
    ("domain", "wanted"),
    [
        ("bücher.example", "xn--bcher-kva.example"),
        ("straße.example", "xn--strae-oqa.example"),  # strasse.example has another owner
        ("βόλος.example", "xn--nxasmm1c.example"),
    ],
)
def test_international_domain(store: LeadStore, domain: str, wanted: str) -> None:
    approve(store, email=f"info@{domain}")
    message = build_message(store.approved_drafts()[0], SENDER)
    assert message["To"] == f"info@{wanted}"


@pytest.mark.parametrize("spelling", ["info@xn--bcher-kva.example", "Info@Bücher.example"])
def test_opt_out_in_either_spelling_stops_the_export(
    store: LeadStore, tmp_path: Path, spelling: str
) -> None:
    approve(store, email="info@bücher.example")
    result = store.unsubscribe(spelling)
    assert result.suppression.value == "info@xn--bcher-kva.example"
    assert [lead.id for lead in result.moved] == [1]
    assert store.is_suppressed(store.get(1))
    assert "Exported 0," in _run(store, "export", str(tmp_path / "out")).stdout


@pytest.mark.parametrize("value", [None, "not an address"])
def test_export_needs_a_sender_email(
    store: LeadStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("OUTREEL_SENDER_EMAIL")
    else:
        monkeypatch.setenv("OUTREEL_SENDER_EMAIL", value)
    result = _run(store, "export", str(tmp_path / "out"))
    assert result.exit_code == 1
    assert "OUTREEL_SENDER_EMAIL" in result.stderr
    assert not (tmp_path / "out").exists()
