"""Lead data: the pipeline states, their allowed transitions and one validated lead.

A lead holds public business contact data only: the business name, its website, an optional
business email and an optional niche. Leads are told apart by their website's domain
(`normalise_domain`), so ``https://www.Shop.example/about`` and ``shop.example`` are the same
lead. What its public website says about its products is kept apart, in `SiteData`.
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum
from urllib.parse import urlsplit

import idna
from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
)


class LeadState(StrEnum):
    """Where a lead is in the pipeline (``meta/02-architecture/agent-pipeline.md``)."""

    NEW = "new"
    ENRICHED = "enriched"
    SKIPPED = "skipped"
    QUALIFIED = "qualified"
    DEMOED = "demoed"
    DRAFTED = "drafted"
    APPROVED = "approved"
    REJECTED = "rejected"
    SENT = "sent"
    REPLIED = "replied"
    WON = "won"
    LOST = "lost"
    UNSUBSCRIBED = "unsubscribed"


TRANSITIONS: dict[LeadState, frozenset[LeadState]] = {
    LeadState.NEW: frozenset({LeadState.ENRICHED, LeadState.SKIPPED, LeadState.DRAFTED}),
    LeadState.ENRICHED: frozenset({LeadState.QUALIFIED, LeadState.SKIPPED}),
    LeadState.SKIPPED: frozenset(),
    LeadState.QUALIFIED: frozenset({LeadState.DEMOED}),
    LeadState.DEMOED: frozenset({LeadState.DRAFTED}),
    LeadState.DRAFTED: frozenset({LeadState.APPROVED, LeadState.REJECTED}),
    LeadState.APPROVED: frozenset({LeadState.SENT, LeadState.UNSUBSCRIBED}),
    LeadState.REJECTED: frozenset(),
    LeadState.SENT: frozenset({LeadState.REPLIED, LeadState.LOST, LeadState.UNSUBSCRIBED}),
    LeadState.REPLIED: frozenset({LeadState.WON, LeadState.LOST, LeadState.UNSUBSCRIBED}),
    LeadState.WON: frozenset(),
    LeadState.LOST: frozenset(),
    LeadState.UNSUBSCRIBED: frozenset(),
}
"""The state diagram of the agent pipeline: the states each state may move to.

``new -> drafted`` lets the operator draft an intro for a lead picked by hand, without the
enrich, filter, score and demo stages; a demo made by hand can be attached to the draft.
``approved -> unsubscribed`` takes an approved, not yet sent lead out of the send queue when
its address or domain is put on the suppression list. ``skipped`` has no way on in the pipeline;
only the operator can take a lead back out of it (`outreel_agent.store.LeadStore.reopen`).
"""

IDLE_STATES = frozenset({LeadState.NEW, LeadState.ENRICHED, LeadState.SKIPPED})
"""States in which a lead was neither chosen for outreach nor contacted."""

EMAIL_STATES = frozenset(
    {
        LeadState.NEW,
        LeadState.ENRICHED,
        LeadState.SKIPPED,
        LeadState.QUALIFIED,
        LeadState.DEMOED,
        LeadState.DRAFTED,
        LeadState.APPROVED,
    }
)
"""States in which a lead's email address may be changed: nobody was written to yet.

After sending it stays as it was, so that an opt-out from the address still finds its lead.
"""

_EMAIL: TypeAdapter[str] = TypeAdapter(EmailStr)


def parse_email(value: str) -> str:
    """Checks an email address as the importer does (syntax only, no lookup).

    Raises:
        ValueError: It is not an email address; the message is one line.
    """
    try:
        return _EMAIL.validate_python(value.strip())
    except ValidationError as exc:
        reason = exc.errors()[0]["msg"].removeprefix("value is not a valid email address: ")
        raise ValueError(f"{value.strip()!r} is not an email address: {reason}") from exc


_SPACES = re.compile(r"[^\S\n\r\v\f\x1c-\x1e\x85\u2028\u2029]+")
"""A run of whitespace that does not break a line (spaces, tabs, non-breaking spaces)."""

_LINE_BREAKS = frozenset("\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029")
"""The characters `str.splitlines` breaks a line at."""


def single_line(value: str) -> str:
    """Returns a text field as one clean line.

    Each run of spaces, tabs and other whitespace that does not break a line (such as a
    non-breaking space) becomes one space, and the ends are trimmed.

    Args:
        value: The field as given.

    Returns:
        The cleaned text.

    Raises:
        ValueError: The text holds a line break or another control or format character
            (Unicode category ``Cc`` or ``Cf``, such as a zero-width space).
    """
    text = _SPACES.sub(" ", value).strip()
    for char in text:
        if char in _LINE_BREAKS or unicodedata.category(char) in {"Cc", "Cf"}:
            raise ValueError("must be a single line without control characters")
    return text


_FENCE = re.compile(r"<{3,}|>{3,}")


def unfence(text: str) -> str:
    """Untrusted text without the ``<<<`` and ``>>>`` marks that fence data in our prompts."""
    return _FENCE.sub(" ", text)


def fence(text: str) -> str:
    """Untrusted text between the marks that our prompts tell the model to read as data.

    The text cannot close the fence itself (`unfence`).
    """
    return f"<<<\n{unfence(text)}\n>>>"


_ADDRESS = re.compile(r"[\w.%+-]{1,64}@[\w.-]{0,252}\w")


def hide_emails(text: str) -> str:
    """Text with every email address replaced by ``[email]``."""
    return _ADDRESS.sub("[email]", text)


_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def ascii_domain(host: str) -> str:
    """Returns a host name in lower case, international labels in their IDNA 2008 form.

    This is the form browsers and mail servers look up. Python's own ``idna`` codec follows
    the older IDNA 2003, which turns ``straße`` into ``strasse``, another owner's domain. It
    is only used for names IDNA 2008 has no form for (such as emoji), and only when it
    changes nothing.

    Args:
        host: The host name; an ASCII one is only lower-cased, not checked.

    Raises:
        ValueError: The name has no such form.
    """
    if host.isascii():
        return host.lower()
    try:
        return idna.encode(host, uts46=True).decode("ascii")
    except idna.IDNAError:
        plain = idna.uts46_remap(host)
        encoded = plain.encode("idna")
        if encoded.decode("idna") != plain:
            raise
        return encoded.decode("ascii")


def legacy_domain(domain: str) -> str:
    """The form in which outreel up to 0.5.0 stored a domain (IDNA 2003).

    Args:
        domain: A domain from `ascii_domain`.

    Returns:
        ``strasse.example`` for the ASCII form of ``straße.example``; nearly always
        ``domain`` itself.
    """
    try:
        return idna.decode(domain).encode("idna").decode("ascii")
    except UnicodeError:
        return domain


def normalise_domain(website: str) -> str:
    """Returns the domain that identifies a lead's website.

    The scheme, ``www.``, port, path, query, letter case and a trailing dot are dropped, and
    international names are converted to their ASCII form (`ascii_domain`), so different
    spellings of one website give one domain.

    Args:
        website: A URL (``https://www.shop.example/about``) or a bare host (``shop.example``).

    Returns:
        The domain, e.g. ``"shop.example"``.

    Raises:
        ValueError: The value is not an ``http``/``https`` website with a domain name (for
            example it is empty, an IP address, a single label like ``localhost``, or holds a
            user name or password).
    """
    text = website.strip()
    if not text:
        raise ValueError("website is empty")
    if "://" not in text:
        text = f"http://{text}"
    parts = urlsplit(text)
    if parts.scheme.lower() not in {"http", "https"}:
        raise ValueError(f"website must be http or https, not {parts.scheme!r}")
    if parts.username is not None or parts.password is not None:
        raise ValueError("website must not contain a user name or password")
    host = (parts.hostname or "").rstrip(".")
    try:
        host = ascii_domain(host)
    except UnicodeError as exc:
        raise ValueError(f"{website.strip()!r} has no valid domain name") from exc
    host = host.removeprefix("www.")
    labels = host.split(".")
    if (
        len(labels) < 2
        or not all(_LABEL.fullmatch(label) for label in labels)
        or labels[-1].isdigit()
    ):
        raise ValueError(f"{website.strip()!r} has no valid domain name")
    return host


class LeadInput(BaseModel):
    """One lead to import, checked before it reaches the store.

    Attributes:
        name: Business name.
        website: The business website as given; its domain identifies the lead.
        email: Public business email address, if known.
        niche: Market niche, e.g. ``"skincare"``, if known.
    """

    model_config = ConfigDict(str_strip_whitespace=True, frozen=True)

    name: str = Field(min_length=1, max_length=200)
    website: str = Field(min_length=1, max_length=2000)
    email: EmailStr | None = None
    niche: str | None = Field(default=None, max_length=100)

    @field_validator("email", "niche", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        """Treats an empty or blank optional field as missing."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("name", "niche")
    @classmethod
    def _single_line(cls, value: str | None) -> str | None:
        """Collapses whitespace and rejects line breaks and control characters."""
        return None if value is None else single_line(value)

    @field_validator("website")
    @classmethod
    def _has_domain(cls, value: str) -> str:
        """Rejects a website whose domain cannot be found (see `normalise_domain`)."""
        normalise_domain(value)
        return value

    @property
    def domain(self) -> str:
        """The normalised domain of `website`."""
        return normalise_domain(self.website)


class SiteProduct(BaseModel):
    """One product a lead's website describes in its structured data.

    Attributes:
        name: Product name.
        description: What the site says about it, or empty.
        brand: Its brand, or empty.
        price: Price as published, e.g. ``"24.99 USD"``, or empty.
        image_urls: Its photo URLs.
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    name: str
    description: str = ""
    brand: str = ""
    price: str = ""
    image_urls: list[str] = []


class SiteData(BaseModel):
    """What was read from a lead's public website (see `outreel_agent.enrich`).

    Email addresses are removed from the title, the text and the product fields.

    Attributes:
        url: The page read, after redirects.
        title: Page title, or empty.
        description: Meta description, or empty.
        text: Start of the page's body text.
        products: Products in the page's structured data.
        image_urls: Photo URLs on the page, best first.
        email: Public business mailbox shown on the page, if any.
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    url: str
    title: str = ""
    description: str = ""
    text: str = ""
    products: list[SiteProduct] = []
    image_urls: list[str] = []
    email: EmailStr | None = None
