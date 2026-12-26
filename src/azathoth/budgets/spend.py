"""The spend ledger: every model call this instance made, written as it is answered (ADR 0164).

A run's record is kept only once the run finishes, so the calls of a run
still running, or of one stopped part way, are in no record yet. Budgets
must count them, so each call is written here the moment it is answered:
what was asked of which model, which model answered, what it cost and how
that is known, and, for a step's call, the step, its run and that run's root.

An unpriced call is written with no cost: unknown is never free (ADR 0132).
Nothing here is ever changed or removed.

A call held to a budget is reserved first, at its ceiling, in one locked
transaction that counts what the budget's calls spent and what is reserved
for calls still being asked, and refuses the reservation if this call would
take them past the budget. A call answered replaces its reservation with
what it cost, in one transaction; a call that fails releases it. A
reservation a process never released, because it died, expires after
`RESERVATION_SECONDS`.

What a budget's calls spent is what each cost, or, for one whose cost is
unknown, its ceiling, when that was known.
"""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from azathoth.budgets.caps import Budget
from azathoth.costs import CostBasis, require_cost_for_basis
from azathoth.persistence import Database, Row, SQLiteDatabase, Table, require_text

SpendKind = Literal["completion", "decision", "embedding"]
"""What a call asked of its model: to complete a prompt, to decide, or to embed texts."""

SPEND_KINDS: Final[tuple[SpendKind, ...]] = ("completion", "decision", "embedding")
"""Every kind of call, in the order they are named."""

RESERVATION_SECONDS: Final = 3_600
"""How long a reservation holds when its process never releases it."""

_TOLERANCE_USD: Final = 1e-9
"""How far past a budget sums of floating-point amounts may land and still be within it."""

MODEL_SPEND_TABLES: Final = (
    Table(
        name="model_spend",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                model_spend (
                    id TEXT NOT NULL PRIMARY KEY,
                    kind TEXT NOT NULL,
                    asked TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    asked_at TEXT NOT NULL,
                    answered_at TEXT NOT NULL,
                    prompt_tokens INTEGER,
                    completion_tokens INTEGER,
                    cost_usd DOUBLE PRECISION,
                    cost_basis TEXT,
                    workflow_id TEXT,
                    run_id TEXT,
                    step_id TEXT,
                    attempt INTEGER,
                    root_run_id TEXT,
                    agent_id TEXT,
                    ceiling_usd DOUBLE PRECISION
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                model_spend_by_answer
            ON model_spend (answered_at)
            """,
            """
            CREATE INDEX IF NOT EXISTS
                model_spend_by_root_run
            ON model_spend (root_run_id)
            """,
            """
            CREATE INDEX IF NOT EXISTS
                model_spend_by_agent
            ON model_spend (agent_id)
            """,
        ),
    ),
    Table(
        name="spend_reservations",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                spend_reservations (
                    id TEXT NOT NULL PRIMARY KEY,
                    ceiling_usd DOUBLE PRECISION NOT NULL,
                    root_run_id TEXT,
                    agent_id TEXT,
                    reserved_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                )
            """,
        ),
    ),
)
"""The tables of the spend ledger and of what is reserved for calls being asked, first
declared in this version, so nothing is backfilled."""


def _stored_time(
    moment: datetime,
) -> str:
    """Return a time as stored: UTC, to the microsecond, so stored times sort as they fall."""

    return moment.astimezone(UTC).isoformat(timespec="microseconds")


class SpentCall(BaseModel):
    """One model call this instance made, as it was answered.

    `asked` is the model as it was asked for, such as
    `openrouter/acme/small@low`; `provider` and `model` are what answered.
    `cost_usd` is None when the cost is unknown, and `cost_basis` says how a
    known cost is known (ADR 0132). `ceiling_usd` is what the call was taken
    to be able to cost before it was asked, None when that was unknown; a
    reply longer than the output allowance costs more than it. A step's call names the step, its
    attempt, its run and workflow, and the root run of its tree; a call made
    outside any step, such as a judge's or an embedding, names none of them.
    A step's call whose tree acts for an agent names the agent too (ADR 0175).
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    id: UUID
    kind: SpendKind
    asked: str = Field(min_length=1)
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    asked_at: datetime
    answered_at: datetime
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cost_usd: float | None = Field(default=None, ge=0.0)
    cost_basis: CostBasis | None = None
    workflow_id: UUID | None = None
    run_id: UUID | None = None
    step_id: UUID | None = None
    attempt: int | None = Field(default=None, ge=1)
    root_run_id: UUID | None = None
    agent_id: UUID | None = None
    ceiling_usd: float | None = Field(default=None, ge=0.0)

    @field_validator("asked_at", "answered_at")
    @classmethod
    def validate_time(
        cls,
        moment: datetime,
    ) -> datetime:
        """Require a time that names its offset, and keep it in UTC.

        Raises:
            ValueError: The time names no offset.
        """

        if moment.tzinfo is None:
            raise ValueError("A spent call's times must name their offset.")

        return moment.astimezone(UTC)

    @model_validator(mode="after")
    def validate_call(self) -> Self:
        """Require a basis only with a cost, an answer no earlier than its asking, and a whole step.

        Raises:
            ValueError: A basis is given without a cost, the call was answered
                before it was asked, or the call names only part of a step.
        """

        require_cost_for_basis(self.cost_usd, self.cost_basis)

        if self.answered_at < self.asked_at:
            raise ValueError("A call cannot be answered before it was asked.")

        step = (self.workflow_id, self.run_id, self.step_id, self.attempt, self.root_run_id)

        if any(part is None for part in step) and any(part is not None for part in step):
            raise ValueError(
                "A step's call names its workflow, run, step, attempt and root run, "
                "and any other call names none of them."
            )

        if self.agent_id is not None and self.root_run_id is None:
            raise ValueError("Only a step's call names the agent its tree acts for.")

        return self


class Reservation(BaseModel):
    """What is held back for one call while it is asked: its ceiling, until it is answered."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    id: UUID
    ceiling_usd: float = Field(ge=0.0)
    root_run_id: UUID | None = None
    agent_id: UUID | None = None
    reserved_at: datetime
    expires_at: datetime

    @field_validator("reserved_at", "expires_at")
    @classmethod
    def validate_time(
        cls,
        moment: datetime,
    ) -> datetime:
        """Require a time that names its offset, and keep it in UTC.

        Raises:
            ValueError: The time names no offset.
        """

        if moment.tzinfo is None:
            raise ValueError("A reservation's times must name their offset.")

        return moment.astimezone(UTC)

    @classmethod
    def at(
        cls,
        identifier: UUID,
        ceiling_usd: float,
        *,
        root_run_id: UUID | None,
        now: datetime,
        agent_id: UUID | None = None,
    ) -> "Reservation":
        """Return a reservation made now, expiring after `RESERVATION_SECONDS`."""

        return cls(
            id=identifier,
            ceiling_usd=ceiling_usd,
            root_run_id=root_run_id,
            agent_id=agent_id,
            reserved_at=now,
            expires_at=now + timedelta(seconds=RESERVATION_SECONDS),
        )


class Hold(BaseModel):
    """One budget a call is held to, and which calls it counts.

    A budget per run counts the calls of one run's tree, by its root. A
    budget per day, week or month counts the calls answered from `since`
    until `until`, of the trees acting for `agent_id` alone when the budget
    names an agent (ADR 0175). Every reservation still held counts against
    any of them, an agent's only those made for its trees.
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    budget: Budget
    root_run_id: UUID | None = None
    agent_id: UUID | None = None
    since: datetime | None = None
    until: datetime | None = None
    given: bool = False
    """Whether the budget per run is the one the root run was given, not the operator's."""

    @model_validator(mode="after")
    def validate_counted(self) -> Self:
        """Require a root for a budget per run, and a window for any other.

        Raises:
            ValueError: A budget per run names no root, or another no window.
        """

        if self.budget.scope == "run":
            if self.root_run_id is None or self.since is not None or self.until is not None:
                raise ValueError("A budget per run counts one run's tree, by its root.")
        elif self.root_run_id is not None or self.since is None or self.until is None:
            raise ValueError("A budget per day, week or month counts the calls of a window.")

        if self.agent_id != self.budget.agent_id:
            raise ValueError("A budget of an agent counts that agent's calls, and any other none.")

        return self

    def counts(
        self,
        root_run_id: UUID | None,
        agent_id: UUID | None,
    ) -> bool:
        """Return whether a call or reservation of this tree and agent counts against it."""

        return (self.root_run_id is None or root_run_id == self.root_run_id) and (
            self.agent_id is None or agent_id == self.agent_id
        )


class Crossing(BaseModel):
    """A budget a call would take spend past: what was spent, and what is reserved."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    budget: Budget
    spent_usd: float = Field(ge=0.0)
    reserved_usd: float = Field(ge=0.0)
    given: bool = False
    """Whether the budget is the one the root run was given, not the operator's."""


def _crosses(
    hold: Hold,
    spent: float,
    reserved: float,
    ceiling: float,
) -> Crossing | None:
    """Return the crossing a call's ceiling would make of a budget, or None."""

    if spent + reserved + ceiling > hold.budget.limit_usd + _TOLERANCE_USD:
        return Crossing(
            budget=hold.budget, spent_usd=spent, reserved_usd=reserved, given=hold.given
        )

    return None


class ModelSpendRepository(Protocol):
    """Where every model call this instance made is written, as it is answered."""

    def record(
        self,
        call: SpentCall,
        *,
        releasing: UUID | None = None,
    ) -> None:
        """Write one call, releasing the reservation it was asked under, in one transaction.

        Raises:
            ValueError: A call with this ID is already written.
        """

        ...

    def reserve(
        self,
        reservation: Reservation,
        holds: tuple[Hold, ...],
    ) -> Crossing | None:
        """Reserve a call's ceiling, unless it would take spend past a budget it is held to.

        Returns the first budget, in the order held, it would cross, and
        reserves nothing then. Reservations expired by the time it is made
        are dropped.
        """

        ...

    def release(
        self,
        reservation_id: UUID,
    ) -> None:
        """Release a reservation whose call failed; one already gone is left as it is."""

        ...

    def reservations(
        self,
    ) -> tuple[Reservation, ...]:
        """Return every reservation held, expired or not, oldest first."""

        ...

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> tuple[SpentCall, ...]:
        """Return the calls answered at or after `since` and before `until`, oldest first.

        With `root_run_id`, only the calls of the steps of that run's tree;
        with `agent_id`, only those of trees that act for that agent.
        """

        ...


class InMemoryModelSpendRepository:
    """Keep the spend ledger in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._calls: dict[UUID, SpentCall] = {}
        self._reservations: dict[UUID, Reservation] = {}
        self._lock = threading.Lock()

    def record(
        self,
        call: SpentCall,
        *,
        releasing: UUID | None = None,
    ) -> None:
        """Write one call, releasing the reservation it was asked under."""

        with self._lock:
            if call.id in self._calls:
                raise ValueError(f"Spent call {call.id} is already recorded.")

            self._calls[call.id] = call

            if releasing is not None:
                self._reservations.pop(releasing, None)

    def reserve(
        self,
        reservation: Reservation,
        holds: tuple[Hold, ...],
    ) -> Crossing | None:
        """Reserve a call's ceiling, unless it would take spend past a budget it is held to."""

        with self._lock:
            now = reservation.reserved_at
            self._reservations = {
                key: held for key, held in self._reservations.items() if held.expires_at > now
            }

            for hold in holds:
                reserved = sum(
                    held.ceiling_usd
                    for held in self._reservations.values()
                    if hold.counts(held.root_run_id, held.agent_id)
                )
                spent = sum(
                    counted_usd(call)
                    for call in self._calls.values()
                    if hold.counts(call.root_run_id, call.agent_id)
                    and (hold.since is None or call.answered_at >= hold.since)
                    and (hold.until is None or call.answered_at < hold.until)
                )
                crossing = _crosses(hold, spent, reserved, reservation.ceiling_usd)

                if crossing is not None:
                    return crossing

            self._reservations[reservation.id] = reservation

        return None

    def release(
        self,
        reservation_id: UUID,
    ) -> None:
        """Release a reservation whose call failed."""

        with self._lock:
            self._reservations.pop(reservation_id, None)

    def reservations(
        self,
    ) -> tuple[Reservation, ...]:
        """Return every reservation held, expired or not, oldest first."""

        with self._lock:
            return tuple(
                sorted(
                    self._reservations.values(),
                    key=lambda held: (held.reserved_at, str(held.id)),
                )
            )

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> tuple[SpentCall, ...]:
        """Return the calls answered in a window, oldest first."""

        return tuple(
            sorted(
                (
                    call
                    for call in self._calls.values()
                    if (since is None or call.answered_at >= since)
                    and (until is None or call.answered_at < until)
                    and (root_run_id is None or call.root_run_id == root_run_id)
                    and (agent_id is None or call.agent_id == agent_id)
                ),
                key=lambda call: (call.answered_at, str(call.id)),
            )
        )


_COLUMNS: Final = (
    "id, kind, asked, provider, model, asked_at, answered_at, prompt_tokens, "
    "completion_tokens, cost_usd, cost_basis, workflow_id, run_id, step_id, attempt, root_run_id, "
    "agent_id, ceiling_usd"
)


class SqlModelSpendRepository:
    """Keep the spend ledger in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(MODEL_SPEND_TABLES)

    def record(
        self,
        call: SpentCall,
        *,
        releasing: UUID | None = None,
    ) -> None:
        """Write one call, releasing the reservation it was asked under, in one transaction.

        Raises:
            ValueError: A call with this ID is already written.
        """

        with self._database.transaction(lock=_RESERVATIONS) as session:
            if releasing is not None:
                session.execute("DELETE FROM spend_reservations WHERE id = ?", (str(releasing),))

            held = session.fetchone("SELECT id FROM model_spend WHERE id = ?", (str(call.id),))

            if held is not None:
                raise ValueError(f"Spent call {call.id} is already recorded.")

            session.execute(
                f"INSERT INTO model_spend ({_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(call.id),
                    call.kind,
                    call.asked,
                    call.provider,
                    call.model,
                    _stored_time(call.asked_at),
                    _stored_time(call.answered_at),
                    call.prompt_tokens,
                    call.completion_tokens,
                    call.cost_usd,
                    call.cost_basis,
                    _text(call.workflow_id),
                    _text(call.run_id),
                    _text(call.step_id),
                    call.attempt,
                    _text(call.root_run_id),
                    _text(call.agent_id),
                    call.ceiling_usd,
                ),
            )

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> tuple[SpentCall, ...]:
        """Return the calls answered in a window, oldest first."""

        conditions: list[str] = []
        parameters: list[str] = []

        if since is not None:
            conditions.append("answered_at >= ?")
            parameters.append(_stored_time(since))

        if until is not None:
            conditions.append("answered_at < ?")
            parameters.append(_stored_time(until))

        if root_run_id is not None:
            conditions.append("root_run_id = ?")
            parameters.append(str(root_run_id))

        if agent_id is not None:
            conditions.append("agent_id = ?")
            parameters.append(str(agent_id))

        where = f"WHERE {' AND '.join(conditions)} " if conditions else ""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                f"SELECT {_COLUMNS} FROM model_spend {where}ORDER BY answered_at, id",
                tuple(parameters),
            )

        return tuple(_call(row) for row in rows)

    def reserve(
        self,
        reservation: Reservation,
        holds: tuple[Hold, ...],
    ) -> Crossing | None:
        """Reserve a call's ceiling, unless it would take spend past a budget it is held to.

        Writers to the reservations serialize on their table's lock, so two
        calls never both take the last of a budget. What is reserved is
        read before what was spent: a call answered between the two reads
        is then counted twice, never not at all.
        """

        now = _stored_time(reservation.reserved_at)

        with self._database.transaction(lock=_RESERVATIONS) as session:
            session.execute("DELETE FROM spend_reservations WHERE expires_at <= ?", (now,))

            for hold in holds:
                counted, parameters = _counted_by(hold)
                reserved = session.fetchone(
                    "SELECT COALESCE(SUM(ceiling_usd), 0) FROM spend_reservations"
                    + ("" if not counted else f" WHERE {' AND '.join(counted)}"),
                    tuple(parameters),
                )
                window = ["answered_at >= ?", "answered_at < ?"] if hold.root_run_id is None else []
                spent = session.fetchone(
                    "SELECT COALESCE(SUM(COALESCE(cost_usd, ceiling_usd, 0)), 0) FROM model_spend "
                    f"WHERE {' AND '.join([*window, *counted])}",
                    (
                        *(
                            (_window(hold.since), _window(hold.until))
                            if hold.root_run_id is None
                            else ()
                        ),
                        *parameters,
                    ),
                )
                crossing = _crosses(
                    hold,
                    _sum(None if spent is None else spent[0]),
                    _sum(None if reserved is None else reserved[0]),
                    reservation.ceiling_usd,
                )

                if crossing is not None:
                    return crossing

            session.execute(
                """
                INSERT INTO spend_reservations (
                    id,
                    ceiling_usd,
                    root_run_id,
                    agent_id,
                    reserved_at,
                    expires_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(reservation.id),
                    reservation.ceiling_usd,
                    _text(reservation.root_run_id),
                    _text(reservation.agent_id),
                    now,
                    _stored_time(reservation.expires_at),
                ),
            )

        return None

    def release(
        self,
        reservation_id: UUID,
    ) -> None:
        """Release a reservation whose call failed; one already gone is left as it is."""

        with self._database.transaction(lock=_RESERVATIONS) as session:
            session.execute("DELETE FROM spend_reservations WHERE id = ?", (str(reservation_id),))

    def reservations(
        self,
    ) -> tuple[Reservation, ...]:
        """Return every reservation held, expired or not, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT id, ceiling_usd, root_run_id, agent_id, reserved_at, expires_at
                FROM spend_reservations
                ORDER BY reserved_at, id
                """
            )

        return tuple(
            Reservation(
                id=UUID(require_text(row[0], "A reservation's ID was not text.")),
                ceiling_usd=_sum(row[1]),
                root_run_id=_identifier(row[2], "root run"),
                agent_id=_identifier(row[3], "agent"),
                reserved_at=datetime.fromisoformat(
                    require_text(row[4], "When a reservation was made was not text.")
                ),
                expires_at=datetime.fromisoformat(
                    require_text(row[5], "When a reservation expires was not text.")
                ),
            )
            for row in rows
        )


def _counted_by(
    hold: Hold,
) -> tuple[list[str], list[str]]:
    """Return the conditions, and their parameters, that pick the tree and agent a hold counts."""

    conditions: list[str] = []
    parameters: list[str] = []

    if hold.root_run_id is not None:
        conditions.append("root_run_id = ?")
        parameters.append(str(hold.root_run_id))

    if hold.agent_id is not None:
        conditions.append("agent_id = ?")
        parameters.append(str(hold.agent_id))

    return conditions, parameters


class SQLiteModelSpendRepository(SqlModelSpendRepository):
    """Keep the spend ledger in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


_RESERVATIONS: Final = "spend_reservations"
"""The table whose lock serializes reserving, answering and releasing calls."""


def counted_usd(
    call: SpentCall,
) -> float:
    """Return what a call counts against a budget: its cost, else its ceiling, else nothing."""

    if call.cost_usd is not None:
        return call.cost_usd

    return 0.0 if call.ceiling_usd is None else call.ceiling_usd


def _window(
    moment: datetime | None,
) -> str:
    """Return a window's edge as stored."""

    assert moment is not None

    return _stored_time(moment)


def _sum(
    value: object,
) -> float:
    """Return a sum the database computed, as a float."""

    if value is None:
        return 0.0

    if isinstance(value, bool) or not isinstance(value, int | float):
        return float(str(value))

    return float(value)


def _text(
    identifier: UUID | None,
) -> str | None:
    """Return an ID as stored, or None."""

    return None if identifier is None else str(identifier)


def _identifier(
    value: object,
    what: str,
) -> UUID | None:
    """Return the ID a column holds, or None."""

    return (
        None if value is None else UUID(require_text(value, f"A spent call's {what} was not text."))
    )


def _count(
    value: object,
    what: str,
) -> int | None:
    """Return the whole number a column holds, or None."""

    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"A spent call's {what} was not a whole number.")

    return value


def _amount(
    value: object,
    what: str,
) -> float | None:
    """Return the amount of US dollars a column holds, or None."""

    if value is None:
        return None

    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError(f"A spent call's {what} was not a number.")

    return float(value)


def _call(
    row: Row,
) -> SpentCall:
    """Return the call one row holds."""

    cost = _amount(row[9], "cost")

    return SpentCall.model_validate(
        {
            "id": _identifier(row[0], "ID"),
            "kind": require_text(row[1], "A spent call's kind was not text."),
            "asked": require_text(row[2], "A spent call's model asked was not text."),
            "provider": require_text(row[3], "A spent call's provider was not text."),
            "model": require_text(row[4], "A spent call's model was not text."),
            "asked_at": datetime.fromisoformat(
                require_text(row[5], "A spent call's asking time was not text.")
            ),
            "answered_at": datetime.fromisoformat(
                require_text(row[6], "A spent call's answer time was not text.")
            ),
            "prompt_tokens": _count(row[7], "prompt tokens"),
            "completion_tokens": _count(row[8], "completion tokens"),
            "cost_usd": cost,
            "cost_basis": (
                None
                if row[10] is None
                else require_text(row[10], "A spent call's cost basis was not text.")
            ),
            "workflow_id": _identifier(row[11], "workflow"),
            "run_id": _identifier(row[12], "run"),
            "step_id": _identifier(row[13], "step"),
            "attempt": _count(row[14], "attempt"),
            "root_run_id": _identifier(row[15], "root run"),
            "agent_id": _identifier(row[16], "agent"),
            "ceiling_usd": _amount(row[17], "ceiling"),
        }
    )


__all__ = [
    "MODEL_SPEND_TABLES",
    "RESERVATION_SECONDS",
    "Crossing",
    "Hold",
    "Reservation",
    "counted_usd",
    "SPEND_KINDS",
    "InMemoryModelSpendRepository",
    "ModelSpendRepository",
    "SQLiteModelSpendRepository",
    "SpendKind",
    "SpentCall",
    "SqlModelSpendRepository",
]
