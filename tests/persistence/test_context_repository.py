"""Tests that a mutable context is kept the same way in either database (ADR 0172)."""

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    CONTEXT_TABLES,
    ContextWriteKind,
    ContextWriter,
    SqlContextRepository,
    agent_slice,
)
from azathoth.persistence import Database
from azathoth.sensitivity import Sensitivity

RUN = UUID("8a000000-0000-4000-8000-000000000301")

AGENT = UUID("8a000000-0000-4000-8000-000000000302")

AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

BY_RUN = ContextWriter.of_run(RUN)


@pytest.fixture
def context(
    database: Database,
) -> SqlContextRepository:
    """Initialize the context's tables, then open the repository over them."""

    database.initialize(CONTEXT_TABLES)

    return SqlContextRepository(database)


def test_values_writes_and_revisions_are_kept(
    context: SqlContextRepository,
) -> None:
    context.set_value(
        CONTEXT_INSTANCE_SLICE,
        "about",
        {"likes": ["tea"], "ratio": 0.5, "note": "Rückgabe"},
        written_by=BY_RUN,
        written_at=AT,
        compartments=("team:a",),
        sensitivity=Sensitivity.RESTRICTED,
    )
    context.set_value(
        CONTEXT_INSTANCE_SLICE,
        "tone",
        "formal",
        written_by=BY_RUN,
        written_at=AT + timedelta(minutes=1),
    )
    context.set_value(
        CONTEXT_INSTANCE_SLICE,
        "tone",
        "warm",
        written_by=BY_RUN,
        written_at=AT + timedelta(minutes=2),
    )
    context.unset_value(
        CONTEXT_INSTANCE_SLICE,
        "about",
        written_by=ContextWriter(),
        written_at=AT + timedelta(minutes=3),
    )

    (tone,) = context.values(CONTEXT_INSTANCE_SLICE)

    assert (tone.key, tone.value, tone.revision) == ("tone", "warm", 3)
    assert context.revision(CONTEXT_INSTANCE_SLICE) == 4
    assert [
        (item.revision, item.key, item.kind) for item in context.history(CONTEXT_INSTANCE_SLICE)
    ] == [
        (1, "about", ContextWriteKind.SET),
        (2, "tone", ContextWriteKind.SET),
        (3, "tone", ContextWriteKind.SET),
        (4, "about", ContextWriteKind.UNSET),
    ]

    first = context.history(CONTEXT_INSTANCE_SLICE, key="about")[0]

    assert first.value == {"likes": ["tea"], "ratio": 0.5, "note": "Rückgabe"}
    assert first.compartments == ("team:a",)
    assert first.sensitivity is Sensitivity.RESTRICTED


def test_slices_are_kept_apart(
    context: SqlContextRepository,
) -> None:
    context.set_value(CONTEXT_INSTANCE_SLICE, "tone", "formal", written_by=BY_RUN, written_at=AT)
    context.set_value(agent_slice(AGENT), "tone", "brisk", written_by=BY_RUN, written_at=AT)

    instance = context.value(CONTEXT_INSTANCE_SLICE, "tone")
    agent = context.value(agent_slice(AGENT), "tone")

    assert instance is not None and instance.value == "formal"
    assert agent is not None and agent.value == "brisk"
    assert context.revision(agent_slice(AGENT)) == 1
