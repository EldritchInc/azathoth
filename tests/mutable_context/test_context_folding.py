"""Tests for folding the writes a compaction superseded (ADR 0176).

Folding removes each write up to a revision that a later write to its key
superseded, and nothing else: each key's latest write is kept, an unset
still in effect included, so a slice's values and revision are as they
were, and its next write raises its revision as before.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    ContextRepository,
    ContextWriter,
    InMemoryContextRepository,
    SQLiteContextRepository,
    agent_slice,
    superseded,
)

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

WRITER = ContextWriter.of_run(UUID("c1760000-0000-4000-8000-000000000501"))


@pytest.fixture(params=["memory", "sqlite"])
def store(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ContextRepository]:
    """Return an empty context, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryContextRepository()
    else:
        yield SQLiteContextRepository(tmp_path / "azathoth.db")


def written(
    store: ContextRepository,
    *writes: tuple[str, str | None],
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> None:
    """Set each key to its value, or unset it given None, a minute apart."""

    for minute, (key, value) in enumerate(writes):
        when = AT + timedelta(minutes=minute)

        if value is None:
            store.unset_value(slice_id, key, written_by=WRITER, written_at=when)
        else:
            store.set_value(slice_id, key, value, written_by=WRITER, written_at=when)


def revisions(
    store: ContextRepository,
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> list[int]:
    """Return the revisions of every write kept of a slice."""

    return [write.revision for write in store.history(slice_id)]


def test_only_writes_a_later_write_superseded_are_folded(
    store: ContextRepository,
) -> None:
    written(
        store,
        ("tone", "formal"),
        ("draft", "Dear Brian,"),
        ("tone", "warm"),
        ("draft", None),
        ("tone", "brisk"),
        ("mood", "calm"),
    )
    values = store.values(CONTEXT_INSTANCE_SLICE)

    removed = store.fold(CONTEXT_INSTANCE_SLICE, through=6)

    assert [write.revision for write in removed] == [1, 2, 3]
    assert revisions(store) == [4, 5, 6]
    assert store.values(CONTEXT_INSTANCE_SLICE) == values
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 6


def test_writes_after_the_revision_folded_through_are_kept(
    store: ContextRepository,
) -> None:
    written(store, ("tone", "formal"), ("tone", "warm"), ("tone", "brisk"))

    removed = store.fold(CONTEXT_INSTANCE_SLICE, through=1)

    assert [write.revision for write in removed] == [1]
    assert revisions(store) == [2, 3]


def test_a_folded_slice_is_written_on_at_its_revision(
    store: ContextRepository,
) -> None:
    written(store, ("tone", "formal"), ("tone", "warm"))
    store.fold(CONTEXT_INSTANCE_SLICE, through=2)
    written(store, ("tone", "brisk"))

    assert revisions(store) == [2, 3]
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 3


def test_folding_one_slice_leaves_another(
    store: ContextRepository,
) -> None:
    other = agent_slice(UUID("c1760000-0000-4000-8000-000000000502"))
    written(store, ("tone", "formal"), ("tone", "warm"))
    written(store, ("tone", "formal"), ("tone", "warm"), slice_id=other)

    store.fold(CONTEXT_INSTANCE_SLICE, through=2)

    assert revisions(store) == [2]
    assert revisions(store, other) == [1, 2]


def test_folding_twice_folds_nothing_more(
    store: ContextRepository,
) -> None:
    written(store, ("tone", "formal"), ("tone", "warm"))
    store.fold(CONTEXT_INSTANCE_SLICE, through=2)

    assert store.fold(CONTEXT_INSTANCE_SLICE, through=2) == ()


def test_superseded_writes_are_worked_out_without_removing_any() -> None:
    context = InMemoryContextRepository()
    written(context, ("tone", "formal"), ("tone", None), ("tone", "warm"))
    history = context.history(CONTEXT_INSTANCE_SLICE)

    assert [write.revision for write in superseded(history, 3)] == [1, 2]
    assert [write.revision for write in superseded(history, 1)] == [1]
    assert superseded(history, 0) == ()
    assert len(context.history(CONTEXT_INSTANCE_SLICE)) == 3

    with pytest.raises(ValueError, match="0 or more"):
        superseded(history, -1)
