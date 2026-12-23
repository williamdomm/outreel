"""The lead store: a SQLite file read and written through the SQLAlchemy 2 ORM.

Seven tables:

- ``leads``: one row per lead (public business contact data only) with its current state.
- ``state_changes``: every state a lead has entered, with a UTC timestamp and a note. A change
  of the email address by hand is a row that leaves the state as it is. Rows are only ever
  added; SQLite triggers abort any ``UPDATE`` or ``DELETE`` on this table, so the history of
  each lead stays auditable (FR-A9).
- ``drafts``: intro messages waiting for, or done with, review (FR-A6, FR-A7).
- ``suppressions``: email addresses and domains that must never be contacted (FR-A3), for
  example after an unsubscribe request. A suppressed lead cannot be drafted or approved.
- ``enrichments``: what each lead's public website says (FR-A2), one row per lead.
- ``scores``: each lead's latest score and the product to demo (FR-A4).
- ``demos``: the sample video rendered for a lead (FR-A5), one row per lead.

Missing tables are added when a store is opened, so a file from an older version is upgraded in
place; existing tables have not changed since 0.4.0. Domains that 0.5.0 and older stored in
their IDNA 2003 form (``strasse.example`` for ``straße.example``) are corrected then too.

The current state in ``leads.state`` and the new ``state_changes`` row are always written in
the same transaction, together with the draft change that caused them.

Every transaction starts with ``BEGIN IMMEDIATE`` (SQLAlchemy's pysqlite recipe: the driver's
own transaction handling is turned off and the ``begin`` event emits the statement), so it
takes SQLite's write lock before it reads anything. Two commands on the same file therefore
run one after the other: the second waits up to `BUSY_TIMEOUT` seconds for the lock and then
sees what the first committed, instead of both reading a pending draft and deciding it twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import cached_property
from pathlib import Path
from types import TracebackType
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    JSON,
    URL,
    Connection,
    DateTime,
    Enum,
    ForeignKey,
    String,
    Text,
    create_engine,
    event,
    func,
    select,
)
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .leads import (
    EMAIL_STATES,
    IDLE_STATES,
    TRANSITIONS,
    LeadInput,
    LeadState,
    SiteData,
    ascii_domain,
    legacy_domain,
    normalise_domain,
    parse_email,
)

logger = logging.getLogger(__name__)

IMPORT_NOTE = "imported"
"""Default note of the first history entry of an imported lead."""

MAX_NOTE = 500
"""Longest history note kept, in characters."""

BUSY_TIMEOUT = 10.0
"""Seconds a transaction waits for another connection's write lock before giving up."""


def _utcnow() -> datetime:
    """Returns the current time in UTC without a time zone (as SQLite stores it)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Declarative base of the lead store tables."""


class SuppressionKind(StrEnum):
    """What a suppression entry blocks: one email address or a whole domain."""

    EMAIL = "email"
    DOMAIN = "domain"


class DraftStatus(StrEnum):
    """Where a draft is in the review queue."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


def _state_type(column: str, enum: type[StrEnum] = LeadState) -> Enum:
    """An enum column stored as text, with a CHECK constraint named after the column."""
    return Enum(
        enum,
        name=f"ck_{column}",
        values_callable=lambda states: [s.value for s in states],
        native_enum=False,
        create_constraint=True,
        length=20,
    )


class Lead(Base):
    """A lead row: public business contact data and the current state."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    website: Mapped[str] = mapped_column(String(2000))
    domain: Mapped[str] = mapped_column(String(253), unique=True, index=True)
    email: Mapped[str | None] = mapped_column(String(320))
    niche: Mapped[str | None] = mapped_column(String(100))
    state: Mapped[LeadState] = mapped_column(_state_type("state"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


class StateChange(Base):
    """One append-only history entry: a lead entered ``to_state`` at ``at``."""

    __tablename__ = "state_changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    from_state: Mapped[LeadState | None] = mapped_column(_state_type("from_state"))
    to_state: Mapped[LeadState] = mapped_column(_state_type("to_state"))
    at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)
    note: Mapped[str | None] = mapped_column(String(500))


class Draft(Base):
    """An intro message drafted for a lead, and its review status."""

    __tablename__ = "drafts"

    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), index=True)
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text())
    demo_path: Mapped[str | None] = mapped_column(String(2000))
    status: Mapped[DraftStatus] = mapped_column(_state_type("status", DraftStatus), index=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


class Suppression(Base):
    """A suppressed email address or domain: leads matching it are never contacted."""

    __tablename__ = "suppressions"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[SuppressionKind] = mapped_column(_state_type("kind", SuppressionKind))
    value: Mapped[str] = mapped_column(String(320), unique=True)
    reason: Mapped[str | None] = mapped_column(String(500))
    created_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


class Enrichment(Base):
    """What a lead's public website says; one row per lead."""

    __tablename__ = "enrichments"

    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), primary_key=True)
    url: Mapped[str] = mapped_column(String(2000))
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(String(1000))
    text: Mapped[str] = mapped_column(Text())
    products: Mapped[list[dict[str, Any]]] = mapped_column(JSON())
    image_urls: Mapped[list[str]] = mapped_column(JSON())
    email: Mapped[str | None] = mapped_column(String(320))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


class Score(Base):
    """A lead's latest score; scoring it again replaces the row."""

    __tablename__ = "scores"

    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), primary_key=True)
    score: Mapped[int] = mapped_column()
    reason: Mapped[str] = mapped_column(String(300))
    product: Mapped[str] = mapped_column(String(200))
    scored_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


class Demo(Base):
    """The sample video rendered for a lead; rendering it again replaces the row."""

    __tablename__ = "demos"

    lead_id: Mapped[int] = mapped_column(ForeignKey("leads.id"), primary_key=True)
    product: Mapped[str] = mapped_column(Text())
    video_path: Mapped[str] = mapped_column(String(2000))
    rendered_at: Mapped[datetime] = mapped_column(DateTime(), default=_utcnow)


_APPEND_ONLY_TRIGGERS = tuple(
    f"CREATE TRIGGER IF NOT EXISTS state_changes_no_{action.lower()} "
    f"BEFORE {action} ON state_changes "
    "BEGIN SELECT RAISE(ABORT, 'state_changes is append-only'); END"
    for action in ("UPDATE", "DELETE")
)
"""SQLite triggers that make the history table append-only."""


@event.listens_for(StateChange.__table__, "after_create")
def _add_append_only_triggers(_table: Any, connection: Connection, **_kw: Any) -> None:
    """Adds `_APPEND_ONLY_TRIGGERS` right after ``state_changes`` is created."""
    for statement in _APPEND_ONLY_TRIGGERS:
        connection.exec_driver_sql(statement)


class LeadRecord(BaseModel):
    """A lead as read from the store.

    Attributes:
        id: Store id.
        name: Business name.
        website: Website as imported.
        domain: Normalised domain; unique in the store.
        email: Public business email, if known.
        niche: Market niche, if known.
        state: Current pipeline state.
        created_at: When the lead was added (UTC).
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: int
    name: str
    website: str
    domain: str
    email: str | None
    niche: str | None
    state: LeadState
    created_at: datetime


class HistoryEntry(BaseModel):
    """One state change of a lead.

    Attributes:
        from_state: The previous state; ``None`` for the first entry.
        to_state: The state entered.
        at: When it happened (UTC).
        note: Why, or where the lead came from.
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    from_state: LeadState | None
    to_state: LeadState
    at: datetime
    note: str | None


class DraftRecord(BaseModel):
    """A drafted intro message as read from the store.

    Attributes:
        id: Store id.
        lead_id: The lead it is addressed to.
        subject: Email subject line.
        body: Email body, with the sender line and the unsubscribe placeholder.
        demo_path: The demo video to attach, if any.
        status: Review status.
        reason: Why it was rejected, if given.
        created_at: When it was drafted (UTC).
        updated_at: When it was last edited, approved or rejected (UTC).
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: int
    lead_id: int
    subject: str
    body: str
    demo_path: str | None
    status: DraftStatus
    reason: str | None
    created_at: datetime
    updated_at: datetime


class EnrichmentRecord(SiteData):
    """A lead's website data as read from the store.

    Attributes:
        lead_id: The lead.
        fetched_at: When the page was read (UTC).
    """

    lead_id: int
    fetched_at: datetime


class ScoreRecord(BaseModel):
    """A lead's score as read from the store.

    Attributes:
        lead_id: The lead.
        score: 0 to 100.
        reason: Why, in one sentence.
        product: Name of the product to demo; empty when the site names none.
        scored_at: When it was scored (UTC).
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    lead_id: int
    score: int
    reason: str
    product: str
    scored_at: datetime


class DemoRecord(BaseModel):
    """A lead's demo as read from the store.

    Attributes:
        lead_id: The lead it was made for, and the only one it may be shown to.
        product: Name of the product shown.
        video_path: Absolute path of the video.
        rendered_at: When it was rendered (UTC).
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    lead_id: int
    product: str
    video_path: str
    rendered_at: datetime


class SuppressionRecord(BaseModel):
    """A suppression entry as read from the store.

    Attributes:
        id: Store id.
        kind: Whether ``value`` is an email address or a domain.
        value: The email address or domain, as `suppression_key` returns it (an address
            added by 0.5.0 or older may have its domain in Unicode).
        reason: Why it was added, if given.
        created_at: When it was added (UTC).
    """

    model_config = ConfigDict(from_attributes=True, frozen=True)

    id: int
    kind: SuppressionKind
    value: str
    reason: str | None
    created_at: datetime


def suppression_key(value: str) -> tuple[SuppressionKind, str]:
    """Returns the kind and stored form of an email address or domain to suppress.

    A value containing ``@`` is an email address; it is lower-cased and its domain put in
    ASCII form, so both spellings of an international address give one. Anything else is a
    website or domain and is normalised with `outreel_agent.leads.normalise_domain` (the
    importer's normaliser), so ``https://www.Shop.example/`` gives ``shop.example``.

    Args:
        value: An email address, a domain or a website URL.

    Returns:
        ``(kind, value)`` as stored.

    Raises:
        ValueError: The value is not an email address (one ``@`` with text on both sides
            and no whitespace) or has no valid domain name.
    """
    text = value.strip()
    if "@" in text:
        local, _, domain = text.rpartition("@")
        if not local or not domain or "@" in local or any(char.isspace() for char in text):
            raise ValueError(f"{text!r} is not an email address")
        try:
            return SuppressionKind.EMAIL, f"{local.lower()}@{ascii_domain(domain)}"
        except ValueError as exc:
            raise ValueError(f"{text!r} is not an email address") from exc
    return SuppressionKind.DOMAIN, normalise_domain(text)


def _ascii_email(email: str) -> str:
    """An email address as `suppression_key` returns it, or lower-cased if it has no such form."""
    try:
        return suppression_key(email)[1]
    except ValueError:
        return email.strip().lower()


def _email_domain(email: str) -> str | None:
    """The normalised domain of an email address, or ``None`` if it has none."""
    try:
        return normalise_domain(email.rpartition("@")[2])
    except ValueError:
        return None


@dataclass(frozen=True)
class SuppressionList:
    """A snapshot of the suppressed email addresses and domains.

    Attributes:
        emails: Suppressed email addresses, as stored.
        domains: Suppressed domains, normalised.
    """

    emails: frozenset[str]
    domains: frozenset[str]

    @cached_property
    def _stored_emails(self) -> dict[str, str]:
        """The stored spelling of every suppressed address, by its ASCII form."""
        return {_ascii_email(email): email for email in self.emails}

    def reason(self, email: str | None, domain: str) -> str | None:
        """Says which entry a lead matches, or ``None`` if it matches none.

        A lead matches when its email address is suppressed, or when its website domain or
        its email's domain is a suppressed domain or a subdomain of one (suppressing
        ``acme.example`` also covers ``shop.acme.example``). An entry for the older IDNA
        2003 form of the lead's domain matches as well, because an opt-out may have been
        stored in it.

        Args:
            email: The lead's email address, if any.
            domain: The lead's normalised website domain.

        Returns:
            The matching email address or domain, or ``None``.
        """
        if email is not None:
            mailbox, _, host = _ascii_email(email).rpartition("@")
            for form in (host, legacy_domain(host)):
                stored = self._stored_emails.get(f"{mailbox}@{form}")
                if stored is not None:
                    return stored
        match = self._domain_match(domain)
        if match is not None:
            return match
        if email is not None:
            email_domain = _email_domain(email)
            if email_domain is not None:
                return self._domain_match(email_domain)
        return None

    def _domain_match(self, domain: str) -> str | None:
        """Returns the suppressed domain that is ``domain`` or one of its parents, if any.

        Args:
            domain: A normalised domain, e.g. ``"shop.acme.example"``.

        Returns:
            The first suppressed domain found from ``domain`` up (``"shop.acme.example"``,
            then ``"acme.example"``), or ``None``. Single labels such as ``"example"`` are not
            checked; a domain is never stored as one.
        """
        for form in (domain, legacy_domain(domain)):
            labels = form.split(".")
            for start in range(len(labels) - 1):
                candidate = ".".join(labels[start:])
                if candidate in self.domains:
                    return candidate
        return None

    def matches(self, email: str | None, domain: str) -> bool:
        """Whether a lead with this email address and website domain is suppressed."""
        return self.reason(email, domain) is not None


@dataclass(frozen=True)
class UnsubscribeResult:
    """What `LeadStore.unsubscribe` did.

    Attributes:
        suppression: The suppression entry (new, or the one already stored).
        created: Whether the entry was new.
        moved: Matching leads moved from ``approved``, ``sent`` or ``replied`` to
            ``unsubscribed``.
        untouched: Matching leads in any other state, left as they were.
    """

    suppression: SuppressionRecord
    created: bool
    moved: list[LeadRecord]
    untouched: list[LeadRecord]


@dataclass(frozen=True)
class ApprovedDraft:
    """An approved draft whose lead is still ``approved``: it was not sent yet.

    Attributes:
        draft: The draft.
        lead: The lead it is addressed to.
        suppressed: The suppression entry the lead matches, or ``None``.
    """

    draft: DraftRecord
    lead: LeadRecord
    suppressed: str | None


@dataclass(frozen=True)
class Qualification:
    """Whether an enriched lead passes the rules of `outreel_agent.qualify`.

    Attributes:
        lead: The lead as it was when the rules were applied.
        problems: One short reason per broken rule; empty when it qualifies.
    """

    lead: LeadRecord
    problems: tuple[str, ...] = ()


class LeadNotFoundError(LookupError):
    """No lead has the requested id."""


class InvalidTransitionError(ValueError):
    """The pipeline does not allow a lead to move between two states."""


class WrongStateError(ValueError):
    """The lead is not in the state that a change to its data needs."""


class DuplicateLeadError(ValueError):
    """A lead with the same domain is already in the store."""


class DraftNotFoundError(LookupError):
    """No draft has the requested id."""


class DraftNotPendingError(ValueError):
    """The draft was already approved or rejected, so it cannot change any more."""


class SuppressedLeadError(ValueError):
    """The lead's email address or domain is on the suppression list, so it is not contacted."""


class AddressInUseError(ValueError):
    """Another lead with this email address was chosen for outreach, contacted or rejected."""


class SendCapError(ValueError):
    """As many messages as allowed per day are marked as sent already."""


class StoreBusyError(RuntimeError):
    """Another connection held the store's write lock for longer than the busy timeout."""


def _move(session: Session, row: Lead, to_state: LeadState, note: str | None) -> LeadState:
    """Moves ``row`` to ``to_state`` in ``session`` and appends the history entry.

    Returns:
        The state the lead left.

    Raises:
        InvalidTransitionError: The pipeline does not allow this move.
    """
    from_state = row.state
    if to_state not in TRANSITIONS[from_state]:
        possible = ", ".join(sorted(state.value for state in TRANSITIONS[from_state]))
        options = f"possible: {possible}" if possible else f"{from_state.value} is final"
        if from_state is LeadState.SKIPPED:
            options = "only `leads reopen` takes a lead out of skipped"
        raise InvalidTransitionError(
            f"Lead {row.id} cannot move from {from_state.value} to {to_state.value} ({options})."
        )
    _append(session, row, to_state, note)
    return from_state


def _append(session: Session, row: Lead, to_state: LeadState, note: str | None) -> None:
    """Sets the state of ``row`` and appends the history entry, without checking the move."""
    session.add(
        StateChange(
            lead_id=row.id,
            from_state=row.state,
            to_state=to_state,
            at=_utcnow(),
            note=note[:MAX_NOTE] if note else note,
        )
    )
    row.state = to_state


def _log_move(lead_id: int, from_state: LeadState, to_state: LeadState, note: str | None) -> None:
    """Logs a committed state change at INFO; JSON logs leave out the note (free text)."""
    move = f"Lead {lead_id}: {from_state.value} -> {to_state.value}"
    logger.info(
        "%s%s",
        move,
        f" ({note})" if note else "",
        extra={"safe_message": move},
    )


def _on_connect(dbapi_connection: Any, _record: Any) -> None:
    """Sets up every new connection: foreign key checks on, transactions left to SQLAlchemy.

    With ``isolation_level = None`` the ``sqlite3`` driver no longer emits its own deferred
    ``BEGIN``; `_begin_immediate` emits the transaction start instead.
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()
    dbapi_connection.isolation_level = None


def _begin_immediate(connection: Connection) -> None:
    """Starts each transaction with ``BEGIN IMMEDIATE``, taking the write lock up front."""
    connection.exec_driver_sql("BEGIN IMMEDIATE")


def _is_locked(exc: OperationalError) -> bool:
    """Whether ``exc`` is SQLite giving up on a lock held by another connection."""
    return "database is locked" in str(exc.orig)


def _suppression_list(session: Session) -> SuppressionList:
    """Reads every suppression entry in ``session``."""
    emails: set[str] = set()
    domains: set[str] = set()
    for kind, value in session.execute(select(Suppression.kind, Suppression.value)):
        (emails if kind is SuppressionKind.EMAIL else domains).add(value)
    return SuppressionList(emails=frozenset(emails), domains=frozenset(domains))


def _refuse_suppressed(session: Session, lead: Lead) -> None:
    """Raises `SuppressedLeadError` when ``lead`` matches the suppression list."""
    match = _suppression_list(session).reason(lead.email, lead.domain)
    if match is not None:
        raise SuppressedLeadError(
            f"Lead {lead.id} is suppressed ({match} is on the suppression list); "
            "it must not be contacted."
        )


def _refuse_address_in_use(session: Session, lead: Lead, address: str) -> None:
    """Raises `AddressInUseError` when another lead with ``address`` is not idle."""
    wanted = _ascii_email(address)
    query = (
        select(Lead)
        .where(Lead.id != lead.id, Lead.email.is_not(None), Lead.state.not_in(IDLE_STATES))
        .order_by(Lead.id)
    )
    for other in session.scalars(query):
        if other.email is not None and _ascii_email(other.email) == wanted:
            raise AddressInUseError(
                f"Lead {lead.id} is {lead.state.value} and lead {other.id} "
                f"({other.state.value}) has the same email address; "
                "one business is not contacted twice."
            )


def _sent_today(session: Session) -> int:
    """Counts the leads that entered ``sent`` since midnight UTC."""
    midnight = _utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    query = select(func.count(StateChange.id)).where(
        StateChange.to_state == LeadState.SENT, StateChange.at >= midnight
    )
    return session.scalar(query) or 0


UNSUBSCRIBE_FROM = frozenset({LeadState.APPROVED, LeadState.SENT, LeadState.REPLIED})
"""The states `LeadStore.unsubscribe` moves a matching lead out of, to ``unsubscribed``."""


def _taken_domains(session: Session) -> set[str]:
    """Returns the domain of every lead, read in ``session``."""
    return set(session.scalars(select(Lead.domain)))


def _correct_domains(session: Session) -> None:
    """Gives leads stored by 0.5.0 or older the domain their website has now.

    Only an international website can differ (see `outreel_agent.leads.ascii_domain`). A lead
    keeps its old domain when another lead already has the right one.
    """
    taken: set[str] | None = None
    for lead in session.scalars(select(Lead).where(Lead.website.op("GLOB")("*[^ -~]*"))):
        try:
            domain = normalise_domain(lead.website)
        except ValueError:
            continue
        if domain == lead.domain:
            continue
        taken = _taken_domains(session) if taken is None else taken
        if domain not in taken:
            logger.info("Lead %d: domain %s corrected to %s", lead.id, lead.domain, domain)
            taken.add(domain)
            lead.domain = domain


class LeadStore:
    """Reads and writes leads and their history in a SQLite file.

    The file and its folder are created on first use. Use as a context manager, or call
    `close` when done.

    Every read and write runs in a ``BEGIN IMMEDIATE`` transaction, so stores (and processes)
    sharing one file take turns; see the module docstring.

    Args:
        path: The SQLite file, e.g. ``data/agent.db``.
        busy_timeout: Seconds to wait for another connection's write lock.

    Raises:
        StoreBusyError: The file stayed locked for ``busy_timeout`` seconds while the tables
            were being created.
    """

    def __init__(self, path: Path, *, busy_timeout: float = BUSY_TIMEOUT) -> None:
        """Opens (and creates if needed) the store at ``path``."""
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._engine = create_engine(
            URL.create("sqlite", database=str(path)), connect_args={"timeout": busy_timeout}
        )
        event.listen(self._engine, "connect", _on_connect)
        event.listen(self._engine, "begin", _begin_immediate)
        self._sessions = sessionmaker(self._engine, expire_on_commit=False)
        try:
            Base.metadata.create_all(self._engine)
            with self._sessions.begin() as session:
                _correct_domains(session)
        except OperationalError as exc:
            self._engine.dispose()
            if _is_locked(exc):
                raise self._busy() from exc
            raise
        logger.debug("Lead store: %s", path)

    def _busy(self) -> StoreBusyError:
        """The error for a lock wait that timed out."""
        return StoreBusyError(
            f"The lead store {self.path} is busy: another command is writing to it. Try again."
        )

    @contextmanager
    def _transaction(self) -> Iterator[Session]:
        """A session in one ``BEGIN IMMEDIATE`` transaction, committed if the block succeeds.

        Raises:
            StoreBusyError: Another connection held the write lock for the busy timeout.
        """
        try:
            with self._sessions.begin() as session:
                yield session
        except OperationalError as exc:
            if _is_locked(exc):
                raise self._busy() from exc
            raise

    def close(self) -> None:
        """Closes every database connection."""
        self._engine.dispose()

    def __enter__(self) -> LeadStore:
        """Returns the store itself."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Closes the store."""
        self.close()

    def domains(self) -> set[str]:
        """Returns the domain of every lead in the store."""
        with self._transaction() as session:
            return _taken_domains(session)

    def add_many(self, leads: Iterable[LeadInput], *, note: str = IMPORT_NOTE) -> list[LeadRecord]:
        """Adds leads in state ``new``, each with its first history entry, in one transaction.

        Args:
            leads: The leads to add; their domains must be new to the store and each other.
            note: Note of each first history entry, e.g. the import file.

        Returns:
            The added leads, in order.

        Raises:
            DuplicateLeadError: A domain is already in the store or repeated in ``leads``;
                nothing is added.
            StoreBusyError: Another connection held the write lock for the busy timeout.
        """
        try:
            return self._add_many(leads, note)
        except IntegrityError as exc:
            if "leads.domain" not in str(exc.orig):
                raise
            raise DuplicateLeadError(
                "A lead with one of these domains was added meanwhile; nothing was added."
            ) from exc

    def _add_many(self, leads: Iterable[LeadInput], note: str) -> list[LeadRecord]:
        """`add_many` without the translation of the unique index error."""
        rows: list[Lead] = []
        with self._transaction() as session:
            taken = _taken_domains(session)
            for lead in leads:
                if lead.domain in taken:
                    raise DuplicateLeadError(f"A lead for {lead.domain} already exists.")
                taken.add(lead.domain)
                row = Lead(
                    name=lead.name,
                    website=lead.website,
                    domain=lead.domain,
                    email=lead.email,
                    niche=lead.niche,
                    state=LeadState.NEW,
                    created_at=_utcnow(),
                )
                session.add(row)
                rows.append(row)
            session.flush()
            for row in rows:
                session.add(
                    StateChange(
                        lead_id=row.id,
                        from_state=None,
                        to_state=LeadState.NEW,
                        at=row.created_at,
                        note=note,
                    )
                )
            return [LeadRecord.model_validate(row) for row in rows]

    def get(self, lead_id: int) -> LeadRecord:
        """Returns one lead.

        Raises:
            LeadNotFoundError: No lead has this id.
        """
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            return LeadRecord.model_validate(row)

    def leads(self, state: LeadState | None = None) -> list[LeadRecord]:
        """Returns leads in the order they were added.

        Args:
            state: Only leads currently in this state; every lead when ``None``.
        """
        query = select(Lead).order_by(Lead.id)
        if state is not None:
            query = query.where(Lead.state == state)
        with self._transaction() as session:
            return [LeadRecord.model_validate(row) for row in session.scalars(query)]

    def history(self, lead_id: int) -> list[HistoryEntry]:
        """Returns every state change of a lead, oldest first.

        Raises:
            LeadNotFoundError: No lead has this id.
        """
        with self._transaction() as session:
            if session.get(Lead, lead_id) is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            query = (
                select(StateChange).where(StateChange.lead_id == lead_id).order_by(StateChange.id)
            )
            return [HistoryEntry.model_validate(row) for row in session.scalars(query)]

    def histories(self) -> dict[int, list[HistoryEntry]]:
        """Returns the state changes of every lead, oldest first, by lead id."""
        found: dict[int, list[HistoryEntry]] = {}
        with self._transaction() as session:
            for row in session.scalars(select(StateChange).order_by(StateChange.id)):
                found.setdefault(row.lead_id, []).append(HistoryEntry.model_validate(row))
        return found

    def transition(self, lead_id: int, to_state: LeadState, note: str | None = None) -> LeadRecord:
        """Moves a lead to a new state and appends the change to its history.

        Args:
            lead_id: The lead.
            to_state: The state to enter; must be allowed from the current one (`TRANSITIONS`).
            note: Why, e.g. ``"no contact on the website"``.

        Returns:
            The lead in its new state.

        Raises:
            LeadNotFoundError: No lead has this id.
            InvalidTransitionError: The pipeline does not allow this move.
        """
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            from_state = _move(session, row, to_state, note)
            record = LeadRecord.model_validate(row)
        _log_move(lead_id, from_state, to_state, note)
        return record

    def set_email(self, lead_id: int, email: str) -> LeadRecord:
        """Sets or replaces a lead's email address by hand; its state stays.

        The history gets an entry with the old and the new address. Nothing is written when
        the lead has this address already. An idle lead may share an address with another one:
        `outreel_agent.qualify` still looks at it. A lead past that step may not.

        Args:
            lead_id: The lead, in one of `outreel_agent.leads.EMAIL_STATES`.
            email: The public business address.

        Returns:
            The lead with its new address.

        Raises:
            ValueError: ``email`` is not an email address.
            LeadNotFoundError: No lead has this id.
            WrongStateError: The lead was written to, or has left the pipeline for good.
            SuppressedLeadError: The lead is on the suppression list, with its old or its new
                address; another address must not get around an opt-out.
            AddressInUseError: The lead is ``qualified`` or further, and another lead with the
                new address was chosen for outreach, contacted or rejected.
        """
        address = parse_email(email)
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            if row.state not in EMAIL_STATES:
                raise WrongStateError(
                    f"Lead {lead_id} is {row.state.value}; its email address can only be "
                    "changed before a message was sent."
                )
            _refuse_suppressed(session, row)
            if row.email == address:
                return LeadRecord.model_validate(row)
            note = f"email set by hand: {row.email or 'none'} -> {address}"
            if row.state not in IDLE_STATES:
                _refuse_address_in_use(session, row, address)
            row.email = address
            _refuse_suppressed(session, row)
            _append(session, row, row.state, note)
            record = LeadRecord.model_validate(row)
        logger.info("Lead %d: email address set by hand", lead_id)
        return record

    def reopen(self, lead_id: int, reason: str) -> LeadRecord:
        """Takes a skipped lead back to the state it was skipped from.

        Args:
            lead_id: The lead, in state ``skipped``.
            reason: Why, kept in the lead's history.

        Returns:
            The lead, ``new`` or ``enriched`` again.

        Raises:
            ValueError: ``reason`` is blank.
            LeadNotFoundError: No lead has this id.
            WrongStateError: The lead is not ``skipped``; other final states stay final.
            SuppressedLeadError: The lead is on the suppression list.
        """
        if not reason.strip():
            raise ValueError("a reason is needed to reopen a lead")
        note = f"reopened: {reason.strip()}"
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            if row.state is not LeadState.SKIPPED:
                raise WrongStateError(
                    f"Lead {lead_id} is {row.state.value}; only skipped leads can be reopened."
                )
            _refuse_suppressed(session, row)
            query = (
                select(StateChange.from_state)
                .where(
                    StateChange.lead_id == lead_id,
                    StateChange.to_state == LeadState.SKIPPED,
                    StateChange.from_state != LeadState.SKIPPED,
                )
                .order_by(StateChange.id.desc())
                .limit(1)
            )
            to_state = session.scalars(query).first() or LeadState.NEW
            _append(session, row, to_state, note)
            record = LeadRecord.model_validate(row)
        _log_move(lead_id, LeadState.SKIPPED, to_state, note)
        return record

    def sent_today(self) -> int:
        """Returns how many leads were marked as sent since midnight UTC."""
        with self._transaction() as session:
            return _sent_today(session)

    def mark_sent(self, lead_id: int, *, cap: int, note: str | None = None) -> LeadRecord:
        """Records that the operator sent a lead's approved message.

        The day's count is read in the same transaction, so parallel commands cannot pass
        the cap together.

        Args:
            lead_id: The lead, in state ``approved``.
            cap: Most leads marked as sent per UTC day.
            note: Kept in the lead's history.

        Returns:
            The lead in its new state.

        Raises:
            LeadNotFoundError: No lead has this id.
            InvalidTransitionError: The lead is not ``approved``.
            SuppressedLeadError: The lead is on the suppression list.
            SendCapError: ``cap`` leads were marked as sent today already.
        """
        note = note or "sent by hand"
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            from_state = _move(session, row, LeadState.SENT, note)
            _refuse_suppressed(session, row)
            session.flush()
            if _sent_today(session) > cap:
                raise SendCapError(
                    f"Lead {lead_id} not marked as sent: the daily cap of {cap} is reached. "
                    "Go on after midnight UTC, or raise OUTREEL_DAILY_SEND_CAP."
                )
            record = LeadRecord.model_validate(row)
        _log_move(lead_id, from_state, LeadState.SENT, note)
        return record

    def enrich(self, lead_id: int, site: SiteData) -> LeadRecord:
        """Saves a lead's website data and moves it to ``enriched``, in one transaction.

        The mailbox found on the site becomes the lead's email address when it has none; an
        imported address is never replaced.

        Args:
            lead_id: The lead, in state ``new``.
            site: What its website says.

        Returns:
            The lead in its new state.

        Raises:
            LeadNotFoundError: No lead has this id.
            InvalidTransitionError: The lead cannot move to ``enriched`` from its state.
        """
        note = f"read {site.url}"
        with self._transaction() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            from_state = _move(session, row, LeadState.ENRICHED, note)
            if row.email is None and site.email is not None:
                row.email = site.email
            session.add(Enrichment(lead_id=lead_id, fetched_at=_utcnow(), **site.model_dump()))
            record = LeadRecord.model_validate(row)
        _log_move(lead_id, from_state, LeadState.ENRICHED, note)
        return record

    def enrichment(self, lead_id: int) -> EnrichmentRecord | None:
        """Returns what a lead's website says, or ``None`` when it was not enriched."""
        with self._transaction() as session:
            row = session.get(Enrichment, lead_id)
            return EnrichmentRecord.model_validate(row) if row is not None else None

    def qualify(
        self,
        rules: Callable[[Sequence[LeadRecord], SuppressionList], list[Qualification]],
        *,
        dry_run: bool = False,
    ) -> list[Qualification]:
        """Moves enriched leads to ``qualified`` or ``skipped`` as ``rules`` decide.

        The rules read the leads and the suppression list, and the moves are written, in one
        transaction, so two runs cannot qualify the same business twice.

        Args:
            rules: Gets every lead and the suppression list; returns a decision per enriched
                lead (see `outreel_agent.qualify.qualify`).
            dry_run: Only return the decisions; nothing is changed.

        Returns:
            The decisions.
        """
        moves: list[tuple[int, LeadState, LeadState, str]] = []
        with self._transaction() as session:
            rows = {row.id: row for row in session.scalars(select(Lead).order_by(Lead.id))}
            leads = [LeadRecord.model_validate(row) for row in rows.values()]
            decisions = rules(leads, _suppression_list(session))
            for decision in [] if dry_run else decisions:
                failed = bool(decision.problems)
                to_state = LeadState.SKIPPED if failed else LeadState.QUALIFIED
                note = f"rules: {'; '.join(decision.problems)}" if failed else "rules passed"
                from_state = _move(session, rows[decision.lead.id], to_state, note)
                moves.append((decision.lead.id, from_state, to_state, note))
        for move in moves:
            _log_move(*move)
        return decisions

    def save_score(self, lead_id: int, *, score: int, reason: str, product: str) -> ScoreRecord:
        """Saves a qualified lead's score, replacing an earlier one; its state stays.

        Args:
            lead_id: The lead.
            score: 0 to 100.
            reason: Why, in one sentence.
            product: Name of the product to demo, or empty.

        Raises:
            LeadNotFoundError: No lead has this id.
            WrongStateError: The lead is not ``qualified``.
        """
        with self._transaction() as session:
            lead = session.get(Lead, lead_id)
            if lead is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            if lead.state is not LeadState.QUALIFIED:
                raise WrongStateError(f"Lead {lead_id} is {lead.state.value}, not qualified.")
            row = session.merge(
                Score(
                    lead_id=lead_id,
                    score=score,
                    reason=reason,
                    product=product,
                    scored_at=_utcnow(),
                )
            )
            record = ScoreRecord.model_validate(row)
        logger.info("Lead %d scored %d", lead_id, score)
        return record

    def scores(self) -> dict[int, ScoreRecord]:
        """Returns the latest score of every scored lead, by lead id."""
        with self._transaction() as session:
            return {
                row.lead_id: ScoreRecord.model_validate(row)
                for row in session.scalars(select(Score))
            }

    def save_demo(self, lead_id: int, *, product: str, video_path: str) -> DemoRecord:
        """Saves a lead's rendered demo and moves it to ``demoed``, in one transaction.

        A lead that is ``demoed`` already keeps its state and gets the new demo.

        Raises:
            LeadNotFoundError: No lead has this id.
            InvalidTransitionError: The lead is neither ``qualified`` nor ``demoed``.
            SuppressedLeadError: The lead is on the suppression list.
        """
        note = f"demo rendered: {product}"
        from_state: LeadState | None = None
        with self._transaction() as session:
            lead = session.get(Lead, lead_id)
            if lead is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            _refuse_suppressed(session, lead)
            if lead.state is not LeadState.DEMOED:
                from_state = _move(session, lead, LeadState.DEMOED, note)
            row = session.merge(
                Demo(lead_id=lead_id, product=product, video_path=video_path, rendered_at=_utcnow())
            )
            record = DemoRecord.model_validate(row)
        if from_state is not None:
            _log_move(lead_id, from_state, LeadState.DEMOED, note)
        return record

    def demo(self, lead_id: int) -> DemoRecord | None:
        """Returns the demo rendered for a lead, or ``None``."""
        with self._transaction() as session:
            row = session.get(Demo, lead_id)
            return DemoRecord.model_validate(row) if row is not None else None

    def add_draft(
        self, lead_id: int, *, subject: str, body: str, demo_path: str | None = None
    ) -> DraftRecord:
        """Saves a pending draft and moves its lead to ``drafted``, in one transaction.

        Args:
            lead_id: The lead the draft is addressed to.
            subject: Email subject line.
            body: Email body.
            demo_path: The demo video to attach, if any.

        Returns:
            The saved draft.

        Raises:
            LeadNotFoundError: No lead has this id.
            InvalidTransitionError: The lead cannot move to ``drafted`` from its state.
            SuppressedLeadError: The lead is on the suppression list.
        """
        with self._transaction() as session:
            lead = session.get(Lead, lead_id)
            if lead is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            _refuse_suppressed(session, lead)
            now = _utcnow()
            row = Draft(
                lead_id=lead_id,
                subject=subject,
                body=body,
                demo_path=demo_path,
                status=DraftStatus.PENDING,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            note = f"draft {row.id} written"
            from_state = _move(session, lead, LeadState.DRAFTED, note)
            record = DraftRecord.model_validate(row)
        _log_move(lead_id, from_state, LeadState.DRAFTED, note)
        return record

    def get_draft(self, draft_id: int) -> DraftRecord:
        """Returns one draft.

        Raises:
            DraftNotFoundError: No draft has this id.
        """
        with self._transaction() as session:
            row = session.get(Draft, draft_id)
            if row is None:
                raise DraftNotFoundError(f"No draft with id {draft_id}.")
            return DraftRecord.model_validate(row)

    def drafts(self, status: DraftStatus | None = None) -> list[DraftRecord]:
        """Returns drafts, oldest first.

        Args:
            status: Only drafts with this review status; every draft when ``None``.
        """
        query = select(Draft).order_by(Draft.id)
        if status is not None:
            query = query.where(Draft.status == status)
        with self._transaction() as session:
            return [DraftRecord.model_validate(row) for row in session.scalars(query)]

    def approved_drafts(self) -> list[ApprovedDraft]:
        """Returns the approved drafts of leads in ``approved``, oldest first.

        The suppression list is checked in the same transaction.
        """
        query = (
            select(Draft, Lead)
            .join(Lead, Lead.id == Draft.lead_id)
            .where(Draft.status == DraftStatus.APPROVED, Lead.state == LeadState.APPROVED)
            .order_by(Draft.id)
        )
        with self._transaction() as session:
            suppressions = _suppression_list(session)
            return [
                ApprovedDraft(
                    draft=DraftRecord.model_validate(draft),
                    lead=LeadRecord.model_validate(lead),
                    suppressed=suppressions.reason(lead.email, lead.domain),
                )
                for draft, lead in session.execute(query)
            ]

    def edit_draft(self, draft_id: int, *, subject: str, body: str) -> DraftRecord:
        """Replaces the subject and body of a pending draft; its lead stays ``drafted``.

        Raises:
            DraftNotFoundError: No draft has this id.
            DraftNotPendingError: The draft was already approved or rejected.
        """
        with self._transaction() as session:
            row = self._pending(session, draft_id)
            row.subject = subject
            row.body = body
            row.updated_at = _utcnow()
            record = DraftRecord.model_validate(row)
        logger.info("Draft %d edited (lead %d stays drafted)", draft_id, record.lead_id)
        return record

    def approve_draft(self, draft_id: int) -> DraftRecord:
        """Approves a pending draft and moves its lead to ``approved``, in one transaction.

        Raises:
            DraftNotFoundError: No draft has this id.
            DraftNotPendingError: The draft was already approved or rejected.
            InvalidTransitionError: The lead is no longer ``drafted``.
            SuppressedLeadError: The lead was put on the suppression list after it was
                drafted; reject the draft instead.
        """
        return self._decide(draft_id, DraftStatus.APPROVED, None)

    def reject_draft(self, draft_id: int, reason: str | None = None) -> DraftRecord:
        """Rejects a pending draft and moves its lead to ``rejected``, in one transaction.

        A rejected lead is never contacted (ADR-0006).

        Args:
            draft_id: The draft.
            reason: Why, kept with the draft and in the lead's history.

        Raises:
            DraftNotFoundError: No draft has this id.
            DraftNotPendingError: The draft was already approved or rejected.
            InvalidTransitionError: The lead is no longer ``drafted``.
        """
        return self._decide(draft_id, DraftStatus.REJECTED, reason)

    def _decide(self, draft_id: int, status: DraftStatus, reason: str | None) -> DraftRecord:
        """Sets a pending draft's final status and moves its lead to the matching state."""
        to_state = LeadState.APPROVED if status is DraftStatus.APPROVED else LeadState.REJECTED
        note = f"draft {draft_id} {status.value}" + (f": {reason}" if reason else "")
        with self._transaction() as session:
            row = self._pending(session, draft_id)
            lead = session.get_one(Lead, row.lead_id)
            if status is DraftStatus.APPROVED:
                _refuse_suppressed(session, lead)
            from_state = _move(session, lead, to_state, note)
            row.status = status
            row.reason = reason
            row.updated_at = _utcnow()
            record = DraftRecord.model_validate(row)
        _log_move(record.lead_id, from_state, to_state, note)
        return record

    def suppressions(self) -> SuppressionList:
        """Returns the suppressed email addresses and domains as one snapshot."""
        with self._transaction() as session:
            return _suppression_list(session)

    def list_suppressions(self) -> list[SuppressionRecord]:
        """Returns every suppression entry, oldest first."""
        with self._transaction() as session:
            query = select(Suppression).order_by(Suppression.id)
            return [SuppressionRecord.model_validate(row) for row in session.scalars(query)]

    def is_suppressed(self, lead: LeadRecord) -> bool:
        """Whether the lead's email, website domain or email domain is suppressed."""
        return self.suppressions().matches(lead.email, lead.domain)

    def suppress(self, value: str, reason: str | None = None) -> SuppressionRecord:
        """Adds an email address or domain to the suppression list; idempotent.

        Args:
            value: An email address (contains ``@``) or a domain or website (see
                `suppression_key`).
            reason: Why, e.g. ``"unsubscribe request"``.

        Returns:
            The entry; the one already stored when ``value`` was suppressed before (its
            reason is kept).

        Raises:
            ValueError: ``value`` is neither an email address nor a valid domain.
        """
        with self._transaction() as session:
            record, _created = self._suppress(session, value, reason)
        return record

    @staticmethod
    def _suppress(
        session: Session, value: str, reason: str | None
    ) -> tuple[SuppressionRecord, bool]:
        """`suppress` inside ``session``; also says whether the entry is new."""
        kind, key = suppression_key(value)
        # The second spelling is how 0.5.0 and older stored an international email address.
        spellings = {key, value.strip().lower()}
        query = select(Suppression).where(Suppression.value.in_(spellings))
        row = session.scalars(query.order_by(Suppression.id)).first()
        created = row is None
        if row is None:
            row = Suppression(kind=kind, value=key, reason=reason, created_at=_utcnow())
            session.add(row)
            session.flush()
        return SuppressionRecord.model_validate(row), created

    def unsubscribe(self, value: str, reason: str | None = None) -> UnsubscribeResult:
        """Suppresses an email address or domain and unsubscribes the leads it matches.

        Matching leads in ``approved`` (an approved draft not sent yet), ``sent`` or
        ``replied`` move to ``unsubscribed`` with a history note, so an approved lead leaves
        the send queue; matching leads in other states keep their state (the suppression list
        keeps them from being drafted or approved). All in one transaction.

        Args:
            value: An email address or a domain or website (see `suppression_key`).
            reason: Why, kept with the entry and in the history note.

        Returns:
            The entry and the leads moved or left as they were.

        Raises:
            ValueError: ``value`` is neither an email address nor a valid domain.
        """
        moves: list[tuple[int, LeadState, str]] = []
        with self._transaction() as session:
            record, created = self._suppress(session, value, reason)
            single = SuppressionList(
                emails=frozenset({record.value} if record.kind is SuppressionKind.EMAIL else ()),
                domains=frozenset({record.value} if record.kind is SuppressionKind.DOMAIN else ()),
            )
            note = f"unsubscribed: {record.value}" + (f" ({reason})" if reason else "")
            moved: list[LeadRecord] = []
            untouched: list[LeadRecord] = []
            for row in session.scalars(select(Lead).order_by(Lead.id)):
                if not single.matches(row.email, row.domain):
                    continue
                if row.state in UNSUBSCRIBE_FROM:
                    from_state = _move(session, row, LeadState.UNSUBSCRIBED, note)
                    moves.append((row.id, from_state, note))
                    moved.append(LeadRecord.model_validate(row))
                else:
                    untouched.append(LeadRecord.model_validate(row))
        for lead_id, from_state, move_note in moves:
            _log_move(lead_id, from_state, LeadState.UNSUBSCRIBED, move_note)
        return UnsubscribeResult(record, created, moved, untouched)

    @staticmethod
    def _pending(session: Session, draft_id: int) -> Draft:
        """Returns a draft row that is still pending.

        Raises:
            DraftNotFoundError: No draft has this id.
            DraftNotPendingError: The draft was already approved or rejected.
        """
        row = session.get(Draft, draft_id)
        if row is None:
            raise DraftNotFoundError(f"No draft with id {draft_id}.")
        if row.status is not DraftStatus.PENDING:
            raise DraftNotPendingError(f"Draft {draft_id} is {row.status.value}, not pending.")
        return row


__all__ = [
    "UNSUBSCRIBE_FROM",
    "ApprovedDraft",
    "Base",
    "Demo",
    "DemoRecord",
    "Draft",
    "DraftNotFoundError",
    "DraftNotPendingError",
    "DraftRecord",
    "DraftStatus",
    "DuplicateLeadError",
    "Enrichment",
    "EnrichmentRecord",
    "HistoryEntry",
    "InvalidTransitionError",
    "Lead",
    "LeadNotFoundError",
    "LeadRecord",
    "LeadStore",
    "Qualification",
    "Score",
    "ScoreRecord",
    "SendCapError",
    "StateChange",
    "StoreBusyError",
    "SuppressedLeadError",
    "Suppression",
    "SuppressionKind",
    "SuppressionList",
    "SuppressionRecord",
    "UnsubscribeResult",
    "WrongStateError",
    "suppression_key",
]
