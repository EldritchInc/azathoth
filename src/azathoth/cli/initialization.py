"""Database initialization for the Azathoth CLI (ADR 0095, ADR 0102)."""

import sqlite3
import sys
from collections.abc import Mapping
from typing import Final

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.run_compaction import report_stored_whole
from azathoth.cli.tools import install_standard_tools
from azathoth.persistence import (
    SCHEMA_VERSION,
    DatabaseSchemaError,
    DatabaseUnavailableError,
    InitializationOutcome,
    PostgresLocation,
    SQLiteLocation,
)
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories, postgres_database

POSTGRES_OUTCOME_MARKS: Final[Mapping[InitializationOutcome, str]] = {
    InitializationOutcome.CREATED: "created",
    InitializationOutcome.UPGRADED: f"upgraded to schema version {SCHEMA_VERSION}",
    InitializationOutcome.CURRENT: "existing",
}
"""How `init` marks a PostgreSQL database, by what initializing it did."""


def initialize_database() -> int:
    """Create the configured database if needed and install the standard tools.

    The database is the one `AZATHOTH_DATABASE` names, or `azathoth.db` in the
    working directory. It is shown, marked as created or existing, and the
    standard tool library is then installed exactly as by
    `azathoth tool install-standard`, so running `init` again is always safe.

    An SQLite database is shown as an absolute path, and missing parent
    directories are created. A PostgreSQL database is shown by its URL
    without its password, and its schema is created, or brought up to date,
    under a lock, so several processes may initialize it at once.

    Runs and journals recorded before 1.8 are counted, and how many are
    left for `azathoth run compact` is said, when any are (ADR 0160).

    Initialization stops at the database and its tools. Authorizing models
    needs provider credentials, so it stays a separate step.
    """

    location = CliRuntimeConfiguration.from_environment().location

    if isinstance(location, PostgresLocation):
        status = _initialize_postgres(location)
    else:
        status = _initialize_sqlite(location)

    if status != 0:
        return status

    status = _compact_observations(location)

    if status != 0:
        return status

    report_stored_whole(location)

    return install_standard_tools()


def _compact_observations(
    location: SQLiteLocation | PostgresLocation,
) -> int:
    """Remove the provider model observations Azathoth 1.7.0 repeated, and say how many.

    Until 1.7.1 a model's fingerprint changed from one process to the next,
    so a model observed unchanged was recorded again by every run. Nothing is
    said when nothing repeats.
    """

    try:
        removed = open_repositories(location).provider_observations.compact()
    except Exception as exc:
        print(
            f"Unable to compact provider model observations in {location.display()}: {exc}",
            file=sys.stderr,
        )
        return 1

    if removed:
        noun = "observation" if removed == 1 else "observations"
        print(f"Removed {removed} repeated provider model {noun}.")

    return 0


def _initialize_sqlite(
    location: SQLiteLocation,
) -> int:
    """Create an SQLite database file, and report whether it existed."""

    database = location.path.absolute()

    existed = database.exists()

    try:
        database.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        sqlite3.connect(database).close()
    except (OSError, sqlite3.Error) as exc:
        print(
            f"Unable to open database {database}: {exc}",
            file=sys.stderr,
        )

        return 1

    print(f"Database: {database} ({'existing' if existed else 'created'})")

    return 0


def _initialize_postgres(
    location: PostgresLocation,
) -> int:
    """Create or upgrade a PostgreSQL schema, and report what initializing it did."""

    try:
        outcome = postgres_database(location).initialize(SCHEMA_TABLES)
    except (DatabaseUnavailableError, DatabaseSchemaError) as exc:
        print(
            str(exc),
            file=sys.stderr,
        )

        return 1
    except Exception as exc:
        print(
            f"Unable to open database {location.display()}: {exc}",
            file=sys.stderr,
        )

        return 1

    print(f"Database: {location.display()} ({POSTGRES_OUTCOME_MARKS[outcome]})")

    return 0


__all__ = [
    "POSTGRES_OUTCOME_MARKS",
    "initialize_database",
]
