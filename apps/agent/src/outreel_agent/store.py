"""The lead store: a SQLite file read and written through the SQLAlchemy 2 ORM.

Two tables:

- ``leads``: one row per lead (public business contact data only) with its current state.
- ``state_changes``: every state a lead has entered, with a UTC timestamp and a note. Rows
  are only ever added; SQLite triggers abort any ``UPDATE`` or ``DELETE`` on this table, so
  the history of each lead stays auditable (FR-A9).

The current state in ``leads.state`` and the new ``state_changes`` row are always written in
the same transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import (
    URL,
    Connection,
    DateTime,
    Enum,
    ForeignKey,
    String,
    create_engine,
    event,
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .leads import TRANSITIONS, LeadInput, LeadState

logger = logging.getLogger(__name__)

IMPORT_NOTE = "imported"
"""Default note of the first history entry of an imported lead."""


def _utcnow() -> datetime:
    """Returns the current time in UTC without a time zone (as SQLite stores it)."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Declarative base of the lead store tables."""


def _state_type(column: str) -> Enum:
    """A `LeadState` column stored as text, with a CHECK constraint named after the column."""
    return Enum(
        LeadState,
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


class LeadNotFoundError(LookupError):
    """No lead has the requested id."""


class InvalidTransitionError(ValueError):
    """The pipeline does not allow a lead to move between two states."""


class DuplicateLeadError(ValueError):
    """A lead with the same domain is already in the store."""


def _enable_foreign_keys(dbapi_connection: Any, _record: Any) -> None:
    """Turns on SQLite foreign key checks for every new connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


class LeadStore:
    """Reads and writes leads and their history in a SQLite file.

    The file and its folder are created on first use. Use as a context manager, or call
    `close` when done.

    Args:
        path: The SQLite file, e.g. ``data/agent.db``.
    """

    def __init__(self, path: Path) -> None:
        """Opens (and creates if needed) the store at ``path``."""
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._engine = create_engine(URL.create("sqlite", database=str(path)))
        event.listen(self._engine, "connect", _enable_foreign_keys)
        Base.metadata.create_all(self._engine)
        self._sessions = sessionmaker(self._engine, expire_on_commit=False)
        logger.debug("Lead store: %s", path)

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
        with self._sessions() as session:
            return set(session.scalars(select(Lead.domain)))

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
        """
        rows: list[Lead] = []
        with self._sessions.begin() as session:
            taken = set(session.scalars(select(Lead.domain)))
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
        with self._sessions() as session:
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
        with self._sessions() as session:
            return [LeadRecord.model_validate(row) for row in session.scalars(query)]

    def history(self, lead_id: int) -> list[HistoryEntry]:
        """Returns every state change of a lead, oldest first.

        Raises:
            LeadNotFoundError: No lead has this id.
        """
        with self._sessions() as session:
            if session.get(Lead, lead_id) is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            query = (
                select(StateChange).where(StateChange.lead_id == lead_id).order_by(StateChange.id)
            )
            return [HistoryEntry.model_validate(row) for row in session.scalars(query)]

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
        with self._sessions.begin() as session:
            row = session.get(Lead, lead_id)
            if row is None:
                raise LeadNotFoundError(f"No lead with id {lead_id}.")
            if to_state not in TRANSITIONS[row.state]:
                raise InvalidTransitionError(
                    f"Lead {lead_id} cannot move from {row.state.value} to {to_state.value}."
                )
            session.add(
                StateChange(
                    lead_id=row.id,
                    from_state=row.state,
                    to_state=to_state,
                    at=_utcnow(),
                    note=note,
                )
            )
            row.state = to_state
            return LeadRecord.model_validate(row)


__all__ = [
    "Base",
    "DuplicateLeadError",
    "HistoryEntry",
    "InvalidTransitionError",
    "Lead",
    "LeadNotFoundError",
    "LeadRecord",
    "LeadStore",
    "StateChange",
]
