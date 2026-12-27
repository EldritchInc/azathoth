"""The database every repository is written against (ADR 0102)."""

from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol

from azathoth.persistence.dialect import Dialect
from azathoth.persistence.location import DatabaseLocation

SCHEMA_TABLE: Final = "azathoth_schema"
"""The table in which a PostgreSQL database records its schema version."""

READ_ONLY_LOCK_MESSAGE: Final = "A read-only transaction takes no lock, since it writes nothing."
"""Why a transaction asked both to lock a table and to only read is refused."""

SCHEMA_VERSION: Final = 12
"""The schema version this Azathoth uses.

Version 2 adds the tables that record a run while it executes (ADR 0105).
Version 3 adds the tables that record revision lineage and portfolio
provenance (ADR 0122). Version 4 adds the table that records who declared
each portfolio entry's data policy (ADR 0123). Version 5 adds the table of
the bearer tokens a remote issues (ADR 0124). Version 6 adds the table of
the last portfolio read from each remote (ADR 0125). Version 7 adds the
table of the remotes an instance names (ADR 0126). Version 8 adds the
tables of a remote's jobs, their events and its runners (ADR 0138).
Version 9 adds the table of the commands named remotes' tokens are printed
by (ADR 0141). Version 10 adds the tables of the answers models gave, by
replay key, and of the runs whose answers are never replayed (ADR 0153).
Version 11 adds the tables of the data labels an operator declares each tool
implementation may be given, and of the side effects the instance refuses
tools do (ADR 0163), and the tables of the spend ledger of every model call and
of the caps the operator sets on spend (ADR 0164), and the tables of the wiki's
subjects, submissions, verdicts, claims and their ends, and of what each tree
not started for production submitted (ADR 0165), and the tables of the
mutable context's values and of every write to them (ADR 0172), and the
tables of agents and of every change to one (ADR 0174), and the table of the
grants of one agent's memory to another (ADR 0175), and the tables of the
workflows an instance names to compact its context, of the compactions they
made and of the attempts that made none (ADR 0176). Version 12 adds the
table of the agent each kept run acts for, so an agent's runs can be listed
(ADR 0178).
"""

Parameter = str | int | float | bytes | None
"""A value bound to a statement's `?`."""

Row = tuple[object, ...]
"""One row a query returned."""


@dataclass(frozen=True)
class Table:
    """One table a repository keeps, as the statements that create it.

    The statements use `IF NOT EXISTS` and the dialect tokens, such as
    `{sequence}`, so they create the same table in either database, and
    creating it again changes nothing.

    A table added after others may need rows for what those tables already
    hold, such as the lineage of revisions imported before it existed. Its
    `backfill` writes them. Initializing runs every backfill once all of its
    tables are created, in the same transaction, given the names of those
    tables, so a backfill reads only tables that exist. A backfill writes
    only rows that are missing, so running it again changes nothing.
    """

    name: str
    statements: tuple[str, ...]
    backfill: "Callable[[Session, frozenset[str]], None] | None" = None


class InitializationOutcome(StrEnum):
    """What initializing a database did."""

    CREATED = "created"
    UPGRADED = "upgraded"
    CURRENT = "current"


class Session(Protocol):
    """The statements of one transaction."""

    def execute(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> int:
        """Execute one statement, and return how many rows it changed.

        Raises:
            IntegrityError: The statement would break a constraint.
        """

        ...

    def fetchone(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> Row | None:
        """Execute one query and return its first row, or None."""

        ...

    def fetchall(
        self,
        statement: str,
        parameters: Sequence[Parameter] = (),
    ) -> list[Row]:
        """Execute one query and return every row."""

        ...


class Database(Protocol):
    """A database in which repositories keep their tables.

    Each repository call is one transaction. A transaction commits when its
    block ends, and rolls back when the block raises.
    """

    @property
    def dialect(
        self,
    ) -> Dialect:
        """Return the SQL dialect the database speaks."""

        ...

    @property
    def location(
        self,
    ) -> DatabaseLocation:
        """Return where the database is."""

        ...

    def transaction(
        self,
        *,
        lock: str | None = None,
        read_only: bool = False,
    ) -> AbstractContextManager[Session]:
        """Run a block as one transaction.

        With `lock`, the transaction first takes an exclusive write lock on
        that table, so writers serialize while readers carry on: numbering
        a new revision reads the latest and writes the next.

        With `read_only`, the transaction only reads. It takes no write
        lock, so read-only transactions run alongside each other and
        alongside a writer, each seeing what was committed when it began
        reading. A read-only transaction takes no `lock`.

        A transaction is never begun inside another on the same thread: each
        holds a connection of its own, so an inner one would not see the
        outer one's writes, and could wait on its locks forever.

        Raises:
            IntegrityError: A statement in the block broke a constraint.
            NestedTransactionError: A transaction of this database is
                already in progress on this thread.
            ReadOnlyTransactionError: A statement in a read-only
                transaction tried to write.
            ValueError: Both `lock` and `read_only` were given.
        """

        ...

    def prepare(
        self,
        tables: Sequence[Table],
    ) -> None:
        """Make sure a repository's tables are ready to use.

        SQLite creates them. PostgreSQL never runs DDL here: it checks that
        the database was initialized with this Azathoth's schema.

        Raises:
            DatabaseSchemaError: The PostgreSQL schema is missing or is not
                this Azathoth's version.
        """

        ...

    def initialize(
        self,
        tables: Sequence[Table],
    ) -> InitializationOutcome:
        """Create every table that is missing, run every backfill, and record the schema version.

        It is safe to run again, and, in PostgreSQL, from several processes
        at once.

        Raises:
            DatabaseSchemaTooNewError: The PostgreSQL schema is newer than
                this Azathoth's.
        """

        ...

    def close(
        self,
    ) -> None:
        """Release the database's connection, if it holds one."""

        ...


def run_backfills(
    session: Session,
    tables: Sequence[Table],
) -> None:
    """Run every table's backfill, in order, given the names of all the tables."""

    present = frozenset(table.name for table in tables)

    for table in tables:
        if table.backfill is not None:
            table.backfill(session, present)


__all__ = [
    "READ_ONLY_LOCK_MESSAGE",
    "SCHEMA_TABLE",
    "SCHEMA_VERSION",
    "Database",
    "InitializationOutcome",
    "Parameter",
    "Row",
    "Session",
    "Table",
    "run_backfills",
]
