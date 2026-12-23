"""Write approved drafts as ``.eml`` files for the operator to send (FR-A8, partial).

Each file is one RFC 5322 message with a real sender, a ``List-Unsubscribe`` mailto header, a
working opt-out line in place of `outreel_agent.drafts.UNSUBSCRIBE_PLACEHOLDER` and the demo
video attached. The operator opens it in their own mail client and sends it; nothing here
opens a connection.
"""

from __future__ import annotations

import logging
import mimetypes
import unicodedata
from datetime import UTC, datetime
from email import message_from_bytes
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import EmailPolicy
from email.utils import make_msgid, parseaddr
from pathlib import Path
from urllib.parse import quote

from pydantic import EmailStr, field_validator

from .drafts import UNSUBSCRIBE_PLACEHOLDER, Sender, compliance_problems
from .leads import ascii_domain
from .store import ApprovedDraft, LeadRecord

logger = logging.getLogger(__name__)

LARGE_ATTACHMENT = 15_000_000
"""Attachments above this many bytes are logged: many mail servers refuse them."""


class ExportError(ValueError):
    """An approved draft cannot be written as a message; the text says why."""


def ascii_address(email: str) -> str:
    """Returns an email address that needs no SMTPUTF8 support, its domain in ASCII form.

    Raises:
        ValueError: The part before the ``@`` is not ASCII, or the domain is not valid.
    """
    mailbox, _, domain = email.rpartition("@")
    if not mailbox.isascii():
        raise ValueError(f"the mailbox name of {email} is not ASCII")
    try:
        return f"{mailbox}@{ascii_domain(domain)}"
    except UnicodeError as exc:
        raise ValueError(f"{email} has no valid domain") from exc


class MailSender(Sender):
    """Who sends the messages: the sender of the drafts plus the address they come from.

    Attributes:
        email: The address in ``From``, which also receives opt-outs.
    """

    email: EmailStr

    @field_validator("email")
    @classmethod
    def _ascii(cls, value: str) -> str:
        """Keeps only addresses every mail client can handle."""
        return ascii_address(value)

    @property
    def opt_out(self) -> str:
        """What replaces the unsubscribe placeholder in a body.

        `outreel_agent.triage` ignores this wording when a reply quotes it; keep them in step.
        """
        return f'reply "unsubscribe" or write to {self.email}'

    @property
    def list_unsubscribe(self) -> str:
        """The ``List-Unsubscribe`` header value (RFC 2369)."""
        return f"<mailto:{quote(self.email, safe='@')}?subject=unsubscribe>"


class _MailPolicy(EmailPolicy):
    """The SMTP policy, but ``List-Unsubscribe`` is never folded.

    The stock policy turns a URL longer than a line into RFC 2047 encoded words, which mail
    clients do not read as a URL.
    """

    def fold_binary(self, name: str, value: str) -> bytes:
        """Serialises one header."""
        if name.lower() == "list-unsubscribe":
            return f"{name}: {value}\r\n".encode("ascii")
        return super().fold_binary(name, value)


_POLICY = _MailPolicy(linesep="\r\n", raise_on_defect=True)


def _header_text(value: str, what: str) -> str:
    """Refuses text that could end a header line and start another one.

    Raises:
        ExportError: The text holds a line break or another control character.
    """
    if len(value.splitlines()) > 1 or any(unicodedata.category(char) == "Cc" for char in value):
        raise ExportError(f"the {what} holds a line break or control character")
    return value


def _squash(text: str) -> str:
    """Text with every run of whitespace as one space."""
    return " ".join(text.split())


def build_message(item: ApprovedDraft, sender: MailSender) -> EmailMessage:
    """Builds the message of one approved draft.

    Args:
        item: The draft and its lead.
        sender: Who sends it.

    Returns:
        The message, ready to be written to a file.

    Raises:
        ExportError: The lead is suppressed or has no usable email address, the body lacks the
            sender or opt-out line, the subject holds control characters, or the demo video
            is missing.
    """
    draft, lead = item.draft, item.lead
    if item.suppressed is not None:
        raise ExportError(f"{item.suppressed} is on the suppression list; do not contact it")
    if lead.email is None:
        raise ExportError("the lead has no email address; copy the message by hand")
    problems = compliance_problems(draft.body)
    if problems:
        raise ExportError("; ".join(problems))
    body = _squash(draft.body)
    if any(_squash(part) not in body for part in (sender.name, sender.address.rstrip("."))):
        raise ExportError(
            "the message was drafted with another sender name or postal address than "
            "OUTREEL_SENDER_NAME and OUTREEL_SENDER_ADDRESS"
        )
    try:
        to = Address(addr_spec=ascii_address(_header_text(lead.email, "lead's email address")))
        from_ = Address(display_name=_header_text(sender.name, "name"), addr_spec=sender.email)
    except ExportError:
        raise
    except ValueError as exc:
        raise ExportError(str(exc)) from exc
    message = EmailMessage(policy=_POLICY)
    message["From"] = from_
    message["To"] = to
    message["Subject"] = _header_text(draft.subject, "subject")
    message["Date"] = datetime.now(UTC)
    message["Message-ID"] = make_msgid(domain=sender.email.rpartition("@")[2])
    message["List-Unsubscribe"] = sender.list_unsubscribe
    message["X-Unsent"] = "1"  # Outlook opens such a file as a draft
    message.set_content(draft.body.replace(UNSUBSCRIBE_PLACEHOLDER, sender.opt_out))
    if draft.demo_path is not None:
        _attach(message, Path(draft.demo_path))
    return message


def _attach(message: EmailMessage, demo: Path) -> None:
    """Attaches the demo video.

    Raises:
        ExportError: It cannot be read.
    """
    try:
        data = demo.read_bytes()
    except OSError as exc:
        raise ExportError(f"cannot read the demo {demo}: {exc.strerror or exc}") from exc
    if len(data) > LARGE_ATTACHMENT:
        logger.warning(
            "%s is %.0f MB; many mail servers refuse attachments that large",
            demo,
            len(data) / 1e6,
        )
    kind = mimetypes.guess_type(demo.name)[0] or "application/octet-stream"
    maintype, _, subtype = kind.partition("/")
    message.add_attachment(
        data,
        maintype=maintype,
        subtype=subtype,
        filename=_header_text(demo.name, "demo's file name"),
    )


def file_name(lead: LeadRecord) -> str:
    """Name of a lead's message file, e.g. ``lead-3-shop.example.eml``."""
    return f"lead-{lead.id}-{lead.domain}.eml"


def addressed_elsewhere(path: Path, lead: LeadRecord) -> bool:
    """Whether a message file names a recipient that is not the lead's email address now.

    A file without a readable ``To`` header does not count.

    Raises:
        OSError: The file cannot be read.
    """
    to = message_from_bytes(path.read_bytes())["To"]
    if to is None or lead.email is None:
        return False
    try:
        wanted = ascii_address(lead.email)
    except ValueError:
        return True  # no message can be written to the address the lead has now
    return parseaddr(str(to))[1].casefold() != wanted.casefold()


def write_message(message: EmailMessage, path: Path) -> None:
    """Writes a message file, replacing an existing one only once it is complete.

    Raises:
        OSError: The file cannot be written.
    """
    part = path.with_name(f"{path.name}.part")
    try:
        part.write_bytes(message.as_bytes())
        part.replace(path)
    finally:
        part.unlink(missing_ok=True)
