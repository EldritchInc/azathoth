"""The spend ledger: every model call this instance made, written as it is answered (ADR 0164).

A run's record is kept only once the run finishes, so the calls of a run
still running, or of one stopped part way, are in no record yet. Budgets
must count them, so each call is written here the moment it is answered:
what was asked of which model, which model answered, what it cost and how
that is known, and, for a step's call, the step, its run and that run's root.

An unpriced call is written with no cost: unknown is never free (ADR 0132).
Nothing here is ever changed or removed.
"""

from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from azathoth.costs import CostBasis, require_cost_for_basis
from azathoth.persistence import Database, Row, SQLiteDatabase, Table, require_text

SpendKind = Literal["completion", "decision", "embedding"]
"""What a call asked of its model: to complete a prompt, to decide, or to embed texts."""

SPEND_KINDS: Final[tuple[SpendKind, ...]] = ("completion", "decision", "embedding")
"""Every kind of call, in the order they are named."""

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
        ),
    ),
)
"""The table of the spend ledger, first declared in this version, so nothing is backfilled."""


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

        return self


class ModelSpendRepository(Protocol):
    """Where every model call this instance made is written, as it is answered."""

    def record(
        self,
        call: SpentCall,
    ) -> None:
        """Write one call.

        Raises:
            ValueError: A call with this ID is already written.
        """

        ...

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
    ) -> tuple[SpentCall, ...]:
        """Return the calls answered at or after `since` and before `until`, oldest first.

        With `root_run_id`, only the calls of the steps of that run's tree.
        """

        ...


class InMemoryModelSpendRepository:
    """Keep the spend ledger in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._calls: dict[UUID, SpentCall] = {}

    def record(
        self,
        call: SpentCall,
    ) -> None:
        """Write one call."""

        if call.id in self._calls:
            raise ValueError(f"Spent call {call.id} is already recorded.")

        self._calls[call.id] = call

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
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
                ),
                key=lambda call: (call.answered_at, str(call.id)),
            )
        )


_COLUMNS: Final = (
    "id, kind, asked, provider, model, asked_at, answered_at, prompt_tokens, "
    "completion_tokens, cost_usd, cost_basis, workflow_id, run_id, step_id, attempt, root_run_id, "
    "ceiling_usd"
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
    ) -> None:
        """Write one call.

        Raises:
            ValueError: A call with this ID is already written.
        """

        with self._database.transaction() as session:
            held = session.fetchone("SELECT id FROM model_spend WHERE id = ?", (str(call.id),))

            if held is not None:
                raise ValueError(f"Spent call {call.id} is already recorded.")

            session.execute(
                f"INSERT INTO model_spend ({_COLUMNS}) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    call.ceiling_usd,
                ),
            )

    def calls(
        self,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        root_run_id: UUID | None = None,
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

        where = f"WHERE {' AND '.join(conditions)} " if conditions else ""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                f"SELECT {_COLUMNS} FROM model_spend {where}ORDER BY answered_at, id",
                tuple(parameters),
            )

        return tuple(_call(row) for row in rows)


class SQLiteModelSpendRepository(SqlModelSpendRepository):
    """Keep the spend ledger in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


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
            "ceiling_usd": _amount(row[16], "ceiling"),
        }
    )


__all__ = [
    "MODEL_SPEND_TABLES",
    "SPEND_KINDS",
    "InMemoryModelSpendRepository",
    "ModelSpendRepository",
    "SQLiteModelSpendRepository",
    "SpendKind",
    "SpentCall",
    "SqlModelSpendRepository",
]
