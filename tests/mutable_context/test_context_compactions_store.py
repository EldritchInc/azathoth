"""Tests for keeping each compaction of a slice, and the attempts that came to none (ADR 0176).

A compaction is kept from when it starts, numbered in its slice, and kept
again as each group is compacted and once it is finished. An attempt is
kept in the order made, under its compaction.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    CompactedGroup,
    CompactionAttemptOutcome,
    CompactorRevision,
    ContextCompaction,
    ContextCompactionAttempt,
    ContextCompactions,
    InMemoryContextCompactions,
    SQLiteContextCompactions,
    agent_slice,
)
from azathoth.mutable_context.contracts import CompactGroup

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

COMPACTOR = CompactorRevision(workflow_id=UUID("c1760000-0000-4000-8000-000000000301"), revision=1)

RUN = UUID("c1760000-0000-4000-8000-000000000302")

EVERYONE = CompactGroup(compartments=("everyone",))

AGENT_SLICE = agent_slice(UUID("c1760000-0000-4000-8000-000000000303"))


@pytest.fixture(params=["memory", "sqlite"])
def compactions(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ContextCompactions]:
    """Return an empty store of compactions, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryContextCompactions()
    else:
        yield SQLiteContextCompactions(tmp_path / "azathoth.db")


def started(
    position: int = 1,
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> ContextCompaction:
    """Return a compaction of a slice just started."""

    return ContextCompaction(
        slice=slice_id, position=position, since=0, through=5, started_by="Eris", started_at=AT
    )


def attempt(
    number: int,
    position: int = 1,
) -> ContextCompactionAttempt:
    """Return an attempt of a compaction that failed."""

    return ContextCompactionAttempt(
        slice=CONTEXT_INSTANCE_SLICE,
        position=position,
        group=EVERYONE,
        compactor=COMPACTOR,
        attempt=number,
        outcome=CompactionAttemptOutcome.FAILED,
        message="The step failed.",
        invocation_id=None,
        run_id=RUN,
        at=AT + timedelta(minutes=number),
    )


def test_a_compaction_is_kept_as_it_goes_on_and_once_finished(
    compactions: ContextCompactions,
) -> None:
    compactions.record(started())
    done = CompactedGroup(
        group=EVERYONE,
        compactor=COMPACTOR,
        run_id=RUN,
        invocation_id=None,
        sets=("style",),
        unsets=("tone",),
        at=AT,
    )
    compactions.record(started().model_copy(update={"groups": (done,)}))
    finished = started().model_copy(
        update={"groups": (done,), "finished_at": AT + timedelta(minutes=1), "revision": 7}
    )
    compactions.record(finished)

    assert compactions.compactions(CONTEXT_INSTANCE_SLICE) == (finished,)
    assert finished.finished
    assert not started().finished


def test_each_slices_compactions_are_its_own_and_oldest_first(
    compactions: ContextCompactions,
) -> None:
    compactions.record(started(2))
    compactions.record(started(1))
    compactions.record(started(1, AGENT_SLICE))

    assert [kept.position for kept in compactions.compactions(CONTEXT_INSTANCE_SLICE)] == [1, 2]
    assert [kept.slice for kept in compactions.compactions(AGENT_SLICE)] == [AGENT_SLICE]
    assert compactions.compactions("agent:c1760000-0000-4000-8000-0000000003ff") == ()


def test_attempts_are_kept_under_their_compaction_in_the_order_made(
    compactions: ContextCompactions,
) -> None:
    compactions.record_attempt(attempt(1))
    compactions.record_attempt(attempt(1, position=2))
    compactions.record_attempt(attempt(2))

    assert [kept.attempt for kept in compactions.attempts(CONTEXT_INSTANCE_SLICE, 1)] == [1, 2]
    assert len(compactions.attempts(CONTEXT_INSTANCE_SLICE, 2)) == 1
    assert compactions.attempts(AGENT_SLICE, 1) == ()
