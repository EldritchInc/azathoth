"""Storing once the runs and journals recorded before 1.8, for the Azathoth CLI (ADR 0160)."""

import sys
from typing import Final
from uuid import UUID

from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.persistence import Database, DatabaseLocation
from azathoth.persistence.repositories import open_repositories
from azathoth.workflows.run_compaction import (
    DEFAULT_BATCH_SIZE,
    StoredWhole,
    compact_journals,
    compact_runs,
    stored_whole,
)

ALREADY_STORED_ONCE: Final = "Every run and journal is already stored once."
"""What `run compact` says when nothing was stored before 1.8."""


def _counted(
    count: int,
    noun: str,
) -> str:
    """Return a count and its noun, plural unless the count is one."""

    return f"{count} {noun}{'' if count == 1 else 's'}"


def stored_whole_notice(
    left: StoredWhole,
) -> str | None:
    """Return what `init` says of the runs and journals left to compact, or None when none are."""

    named = [
        _counted(count, noun)
        for count, noun in ((left.runs, "run"), (left.journals, "journal"))
        if count
    ]

    if not named:
        return None

    verb = "was" if left.runs + left.journals == 1 else "were"

    return f"{' and '.join(named)} {verb} stored before 1.8; azathoth run compact stores each once."


def report_stored_whole(
    location: DatabaseLocation,
) -> None:
    """Say how many runs and journals are left to compact, if any; init's last word on runs.

    A count that cannot be made is reported, and initialization goes on.
    """

    try:
        notice = stored_whole_notice(stored_whole(open_repositories(location).database))
    except Exception as exc:
        print(
            f"Unable to count the runs stored before 1.8 in {location.display()}: {exc}",
            file=sys.stderr,
        )
        return

    if notice is not None:
        print(notice)


def _compact_every_run(
    database: Database,
    total: int,
    batch_size: int,
) -> None:
    """Store once every run stored whole, a batch at a time, saying how far each batch came."""

    done = 0
    after: int | None = None

    while True:
        compacted, after = compact_runs(database, after=after, batch_size=batch_size)
        done += compacted

        if compacted:
            print(f"Runs: {done} of {total} stored once.", flush=True)

        if after is None:
            return


def _compact_every_journal(
    database: Database,
    total: int,
    batch_size: int,
) -> None:
    """Store once every journal stored whole, a batch at a time, saying how far each batch came."""

    done = 0
    after: UUID | None = None

    while True:
        compacted, after = compact_journals(database, after=after, batch_size=batch_size)
        done += compacted

        if compacted:
            print(f"Journals: {done} of {total} stored once.", flush=True)

        if after is None:
            return


def compact_stored_runs(
    *,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> int:
    """Store once every run and journal of this machine's database recorded before 1.8.

    Runs are rewritten first, then journals, each a batch at a time, and a
    line after each batch says how many are done. Each batch is kept once
    it is written, so a compaction stopped part way is picked up by running
    it again.
    """

    location = CliRuntimeConfiguration.from_environment().location

    try:
        database = open_repositories(location).database
        left = stored_whole(database)

        if left == StoredWhole(runs=0, journals=0):
            print(ALREADY_STORED_ONCE)
            return 0

        if left.runs:
            _compact_every_run(database, left.runs, batch_size)

        if left.journals:
            _compact_every_journal(database, left.journals, batch_size)
    except Exception as exc:
        print(
            f"Unable to compact the runs in {location.display()}: {exc}",
            file=sys.stderr,
        )
        return 1

    return 0


__all__ = [
    "ALREADY_STORED_ONCE",
    "compact_stored_runs",
    "report_stored_whole",
    "stored_whole_notice",
]
