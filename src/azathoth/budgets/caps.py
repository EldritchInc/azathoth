"""The caps an operator sets on what this instance spends on models (ADR 0164).

A budget caps one run's tree, by default or for one workflow's runs, or
everything the instance spends in a UTC calendar day, ISO week or month, as
the spend report counts them, or everything the runs acting for one agent
spend in such a period (ADR 0175). Each is kept with who set it and when, and
setting one again replaces it.

Before a call, what it may cost is its prompt at the input price and an
allowance of output tokens at the output price, since a reply's length
cannot yet be capped. The operator may set the allowance; until then it is
`DEFAULT_OUTPUT_ALLOWANCE_TOKENS`.
"""

import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, Protocol, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from azathoth.persistence import Database, Row, SQLiteDatabase, Table, require_text
from azathoth.revisions import Author

BudgetScope = Literal["run", "day", "week", "month"]
"""What a budget caps: one run's tree, or the instance's spend in a UTC day, week or month."""

BUDGET_SCOPES: Final[tuple[BudgetScope, ...]] = ("run", "day", "week", "month")
"""Every scope, in the order budgets are listed."""

DEFAULT_OUTPUT_ALLOWANCE_TOKENS: Final = 4_096
"""The output tokens a call is taken to be able to cost until the operator says otherwise."""

OUTPUT_ALLOWANCE_SETTING: Final = "output_allowance_tokens"
"""The name the output allowance is kept under."""

_ANY_WORKFLOW: Final = ""
"""How a budget per run that names no workflow is kept."""

_ANY_AGENT: Final = ""
"""How a budget that names no agent is kept."""

BUDGET_TABLES: Final = (
    Table(
        name="budgets",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                budgets (
                    scope TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    agent_id TEXT NOT NULL,
                    limit_usd DOUBLE PRECISION NOT NULL,
                    author_name TEXT,
                    author_email TEXT,
                    set_at TEXT NOT NULL,
                    PRIMARY KEY (scope, workflow_id, agent_id)
                )
            """,
        ),
    ),
    Table(
        name="budget_settings",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                budget_settings (
                    name TEXT NOT NULL PRIMARY KEY,
                    value TEXT NOT NULL,
                    author_name TEXT,
                    author_email TEXT,
                    set_at TEXT NOT NULL
                )
            """,
        ),
    ),
)
"""The tables of the caps an operator sets, first declared in this version, so nothing is
backfilled."""


def _utc(
    moment: datetime,
) -> datetime:
    """Require a time that names its offset, and return it in UTC.

    Raises:
        ValueError: The time names no offset.
    """

    if moment.tzinfo is None:
        raise ValueError("A budget's time must name its offset.")

    return moment.astimezone(UTC)


class Budget(BaseModel):
    """One cap on what this instance spends, who set it, and when.

    A budget per run caps everything a run's tree spends: the run, and every
    child it starts. One that names a workflow caps that workflow's runs in
    place of the budget per run that names none. A budget per day, week or
    month caps everything the instance spends in that UTC calendar period;
    one that names an agent caps what the runs acting for that agent spend
    in it, beside the instance's (ADR 0175).
    """

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    scope: BudgetScope
    workflow_id: UUID | None = None
    agent_id: UUID | None = None
    limit_usd: float = Field(ge=0.0)
    author: Author | None = None
    set_at: datetime

    @field_validator("limit_usd")
    @classmethod
    def validate_limit(
        cls,
        limit: float,
    ) -> float:
        """Require a finite amount.

        Raises:
            ValueError: The amount is not finite.
        """

        if not math.isfinite(limit):
            raise ValueError("A budget is a finite amount of US dollars.")

        return limit

    @field_validator("set_at")
    @classmethod
    def validate_set_at(
        cls,
        moment: datetime,
    ) -> datetime:
        """Keep the time it was set in UTC."""

        return _utc(moment)

    @model_validator(mode="after")
    def validate_workflow(self) -> Self:
        """Let only a budget per run name a workflow, and only one per period name an agent.

        Raises:
            ValueError: A budget per day, week or month names a workflow, or
                a budget per run names an agent.
        """

        if self.workflow_id is not None and self.scope != "run":
            raise ValueError("Only a budget per run names a workflow.")

        if self.agent_id is not None and self.scope == "run":
            raise ValueError("Only a budget per day, week or month names an agent.")

        return self


class OutputAllowance(BaseModel):
    """The output tokens a call is taken to be able to cost, and who set them, if anyone did."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    tokens: int = Field(gt=0)
    author: Author | None = None
    set_at: datetime | None = None

    @field_validator("set_at")
    @classmethod
    def validate_set_at(
        cls,
        moment: datetime | None,
    ) -> datetime | None:
        """Keep the time it was set in UTC."""

        return None if moment is None else _utc(moment)

    @property
    def default(
        self,
    ) -> bool:
        """Return whether this is the default, which nobody set."""

        return self.set_at is None


DEFAULT_OUTPUT_ALLOWANCE: Final = OutputAllowance(tokens=DEFAULT_OUTPUT_ALLOWANCE_TOKENS)
"""The output allowance until the operator sets one."""


def usd(
    amount: float,
) -> str:
    """Return an amount of US dollars as a budget shows it: to the cent, or as finely as it is."""

    if round(amount, 2) == amount:
        return f"${amount:,.2f}"

    return "$" + f"{amount:,.10f}".rstrip("0")


def _order(
    budget: Budget,
) -> tuple[int, str, str]:
    """Return where a budget is listed: by scope, one naming no workflow or agent first."""

    return (
        BUDGET_SCOPES.index(budget.scope),
        "" if budget.workflow_id is None else str(budget.workflow_id),
        "" if budget.agent_id is None else str(budget.agent_id),
    )


class BudgetRepository(Protocol):
    """Where the caps an operator sets on spend are kept."""

    def set_budget(
        self,
        scope: BudgetScope,
        limit_usd: float,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
        author: Author | None = None,
    ) -> Budget:
        """Set one budget, replacing any of its scope, workflow and agent.

        Raises:
            ValueError: The amount is negative or not finite, a budget per
                day, week or month names a workflow, or one per run an agent.
        """

        ...

    def clear_budget(
        self,
        scope: BudgetScope,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> bool:
        """Clear one budget; return whether one was set."""

        ...

    def budgets(
        self,
    ) -> tuple[Budget, ...]:
        """Return every budget: per run, then per day, week and month."""

        ...

    def set_output_allowance(
        self,
        tokens: int | None,
        *,
        author: Author | None = None,
    ) -> OutputAllowance:
        """Set the output allowance, or with None return to the default; return what stands.

        Raises:
            ValueError: The tokens are not positive.
        """

        ...

    def output_allowance(
        self,
    ) -> OutputAllowance:
        """Return the output allowance that stands."""

        ...


class InMemoryBudgetRepository:
    """Keep the caps on spend in memory, for tests and short-lived instances."""

    def __init__(self) -> None:
        self._budgets: dict[tuple[BudgetScope, UUID | None, UUID | None], Budget] = {}
        self._allowance = DEFAULT_OUTPUT_ALLOWANCE

    def set_budget(
        self,
        scope: BudgetScope,
        limit_usd: float,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
        author: Author | None = None,
    ) -> Budget:
        """Set one budget, replacing any of its scope, workflow and agent."""

        budget = Budget(
            scope=scope,
            workflow_id=workflow_id,
            agent_id=agent_id,
            limit_usd=limit_usd,
            author=author,
            set_at=datetime.now(UTC),
        )
        self._budgets[(scope, workflow_id, agent_id)] = budget

        return budget

    def clear_budget(
        self,
        scope: BudgetScope,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> bool:
        """Clear one budget; return whether one was set."""

        return self._budgets.pop((scope, workflow_id, agent_id), None) is not None

    def budgets(
        self,
    ) -> tuple[Budget, ...]:
        """Return every budget, in the order they are listed."""

        return tuple(sorted(self._budgets.values(), key=_order))

    def set_output_allowance(
        self,
        tokens: int | None,
        *,
        author: Author | None = None,
    ) -> OutputAllowance:
        """Set the output allowance, or return to the default."""

        self._allowance = (
            DEFAULT_OUTPUT_ALLOWANCE
            if tokens is None
            else OutputAllowance(tokens=tokens, author=author, set_at=datetime.now(UTC))
        )

        return self._allowance

    def output_allowance(
        self,
    ) -> OutputAllowance:
        """Return the output allowance that stands."""

        return self._allowance


class SqlBudgetRepository:
    """Keep the caps on spend in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(BUDGET_TABLES)

    def set_budget(
        self,
        scope: BudgetScope,
        limit_usd: float,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
        author: Author | None = None,
    ) -> Budget:
        """Set one budget, replacing any of its scope, workflow and agent."""

        budget = Budget(
            scope=scope,
            workflow_id=workflow_id,
            agent_id=agent_id,
            limit_usd=limit_usd,
            author=author,
            set_at=datetime.now(UTC),
        )
        key = _key(scope, workflow_id, agent_id)

        with self._database.transaction() as session:
            session.execute(
                "DELETE FROM budgets WHERE scope = ? AND workflow_id = ? AND agent_id = ?", key
            )
            session.execute(
                """
                INSERT INTO budgets (
                    scope,
                    workflow_id,
                    agent_id,
                    limit_usd,
                    author_name,
                    author_email,
                    set_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    *key,
                    budget.limit_usd,
                    None if author is None else author.name,
                    None if author is None else author.email,
                    budget.set_at.isoformat(),
                ),
            )

        return budget

    def clear_budget(
        self,
        scope: BudgetScope,
        *,
        workflow_id: UUID | None = None,
        agent_id: UUID | None = None,
    ) -> bool:
        """Clear one budget; return whether one was set."""

        with self._database.transaction() as session:
            cleared = session.execute(
                "DELETE FROM budgets WHERE scope = ? AND workflow_id = ? AND agent_id = ?",
                _key(scope, workflow_id, agent_id),
            )

        return cleared > 0

    def budgets(
        self,
    ) -> tuple[Budget, ...]:
        """Return every budget, in the order they are listed."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT scope, workflow_id, agent_id, limit_usd, author_name, author_email, set_at
                FROM budgets
                """
            )

        return tuple(sorted((_budget(row) for row in rows), key=_order))

    def set_output_allowance(
        self,
        tokens: int | None,
        *,
        author: Author | None = None,
    ) -> OutputAllowance:
        """Set the output allowance, or return to the default."""

        if tokens is None:
            with self._database.transaction() as session:
                session.execute(
                    "DELETE FROM budget_settings WHERE name = ?", (OUTPUT_ALLOWANCE_SETTING,)
                )

            return DEFAULT_OUTPUT_ALLOWANCE

        allowance = OutputAllowance(tokens=tokens, author=author, set_at=datetime.now(UTC))

        assert allowance.set_at is not None

        with self._database.transaction() as session:
            session.execute(
                "DELETE FROM budget_settings WHERE name = ?", (OUTPUT_ALLOWANCE_SETTING,)
            )
            session.execute(
                """
                INSERT INTO budget_settings (name, value, author_name, author_email, set_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    OUTPUT_ALLOWANCE_SETTING,
                    str(tokens),
                    None if author is None else author.name,
                    None if author is None else author.email,
                    allowance.set_at.isoformat(),
                ),
            )

        return allowance

    def output_allowance(
        self,
    ) -> OutputAllowance:
        """Return the output allowance that stands."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                """
                SELECT value, author_name, author_email, set_at
                FROM budget_settings
                WHERE name = ?
                """,
                (OUTPUT_ALLOWANCE_SETTING,),
            )

        if row is None:
            return DEFAULT_OUTPUT_ALLOWANCE

        return OutputAllowance(
            tokens=int(require_text(row[0], "The output allowance was not text.")),
            author=_author(row[1], row[2]),
            set_at=datetime.fromisoformat(
                require_text(row[3], "When the output allowance was set was not text.")
            ),
        )


class SQLiteBudgetRepository(SqlBudgetRepository):
    """Keep the caps on spend in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


def _author(
    name: object,
    email: object,
) -> Author | None:
    """Return the author two columns hold, or None."""

    if name is None:
        return None

    return Author(
        name=require_text(name, "A budget's author name was not text."),
        email=None
        if email is None
        else require_text(email, "A budget's author email was not text."),
    )


def _budget(
    row: Row,
) -> Budget:
    """Return the budget one row holds."""

    workflow = require_text(row[1], "A budget's workflow was not text.")
    agent = require_text(row[2], "A budget's agent was not text.")
    limit = row[3]

    if isinstance(limit, bool) or not isinstance(limit, int | float):
        raise ValueError("A budget's amount was not a number.")

    return Budget.model_validate(
        {
            "scope": require_text(row[0], "A budget's scope was not text."),
            "workflow_id": None if workflow == _ANY_WORKFLOW else UUID(workflow),
            "agent_id": None if agent == _ANY_AGENT else UUID(agent),
            "limit_usd": float(limit),
            "author": _author(row[4], row[5]),
            "set_at": datetime.fromisoformat(
                require_text(row[6], "When a budget was set was not text.")
            ),
        }
    )


def _key(
    scope: BudgetScope,
    workflow_id: UUID | None,
    agent_id: UUID | None,
) -> tuple[str, str, str]:
    """Return how a budget's scope, workflow and agent are kept."""

    return (
        scope,
        _ANY_WORKFLOW if workflow_id is None else str(workflow_id),
        _ANY_AGENT if agent_id is None else str(agent_id),
    )


__all__ = [
    "BUDGET_SCOPES",
    "BUDGET_TABLES",
    "DEFAULT_OUTPUT_ALLOWANCE",
    "DEFAULT_OUTPUT_ALLOWANCE_TOKENS",
    "Budget",
    "BudgetRepository",
    "BudgetScope",
    "InMemoryBudgetRepository",
    "OutputAllowance",
    "SQLiteBudgetRepository",
    "SqlBudgetRepository",
    "usd",
]
