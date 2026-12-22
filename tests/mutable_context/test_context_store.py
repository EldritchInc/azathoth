"""Tests for where a mutable context is kept: its values and every write (ADR 0172).

Each slice has a revision, 0 until it is first written, raised by every
write to it. The last writer wins: a value is what its key's latest set
wrote, until an unset removes it. Every set and unset is kept as it was
made, in the order made, and none is ever changed or removed.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.mutable_context import (
    CONTEXT_INSTANCE_SLICE,
    CONTEXT_TABLES,
    ContextRepository,
    ContextValue,
    ContextWrite,
    ContextWriteKind,
    ContextWriter,
    InMemoryContextRepository,
    SQLiteContextRepository,
    agent_slice,
)
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories
from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity

RUN = UUID("8a000000-0000-4000-8000-000000000201")

STEP = UUID("8a000000-0000-4000-8000-000000000202")

AGENT = UUID("8a000000-0000-4000-8000-000000000203")

AT = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

BY_RUN = ContextWriter.of_run(RUN, STEP)

BY_OPERATOR = ContextWriter.of_author(Author(name="Eris", email="eris@example.com"))


@pytest.fixture(params=["memory", "sqlite"])
def store(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ContextRepository]:
    yield (
        InMemoryContextRepository()
        if request.param == "memory"
        else SQLiteContextRepository(tmp_path / "azathoth.db")
    )


def at(minutes: int) -> datetime:
    """Return a moment some minutes after the first."""

    return AT + timedelta(minutes=minutes)


def put(
    store: ContextRepository,
    key: str,
    value: JsonValue,
    minutes: int = 0,
    *,
    slice_id: str = CONTEXT_INSTANCE_SLICE,
) -> ContextValue:
    """Set a key of a slice, written by the run's step."""

    return store.set_value(
        slice_id,
        key,
        value,
        written_by=BY_RUN,
        written_at=at(minutes),
    )


# Revisions


def test_a_slice_never_written_is_at_revision_0_and_holds_nothing(
    store: ContextRepository,
) -> None:
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 0
    assert store.values(CONTEXT_INSTANCE_SLICE) == ()
    assert store.value(CONTEXT_INSTANCE_SLICE, "tone") is None
    assert store.history(CONTEXT_INSTANCE_SLICE) == ()


def test_every_write_raises_its_slices_revision(
    store: ContextRepository,
) -> None:
    first = put(store, "tone", "formal")
    second = put(store, "pace", "slow", 1)

    assert (first.revision, second.revision) == (1, 2)
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 2

    store.unset_value(CONTEXT_INSTANCE_SLICE, "tone", written_by=BY_RUN, written_at=at(2))

    assert store.revision(CONTEXT_INSTANCE_SLICE) == 3


def test_each_slice_has_a_revision_of_its_own(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    put(store, "tone", "brisk", 1, slice_id=agent_slice(AGENT))
    put(store, "pace", "slow", 2, slice_id=agent_slice(AGENT))

    assert store.revision(CONTEXT_INSTANCE_SLICE) == 1
    assert store.revision(agent_slice(AGENT)) == 2
    assert store.value(CONTEXT_INSTANCE_SLICE, "tone") == ContextValue(
        slice=CONTEXT_INSTANCE_SLICE,
        key="tone",
        value="formal",
        revision=1,
        written_by=BY_RUN,
        written_at=AT,
    )
    assert [value.key for value in store.values(agent_slice(AGENT))] == ["pace", "tone"]


# Values


def test_a_set_returns_and_keeps_the_value_as_written(
    store: ContextRepository,
) -> None:
    written = store.set_value(
        CONTEXT_INSTANCE_SLICE,
        "about",
        {"likes": ["tea", "rain"], "count": 2, "ratio": 0.5},
        written_by=BY_OPERATOR,
        written_at=AT,
        compartments=("team:a",),
        sensitivity=Sensitivity.RESTRICTED,
    )

    assert written == ContextValue(
        slice=CONTEXT_INSTANCE_SLICE,
        key="about",
        value={"likes": ["tea", "rain"], "count": 2, "ratio": 0.5},
        compartments=("team:a",),
        sensitivity=Sensitivity.RESTRICTED,
        revision=1,
        written_by=BY_OPERATOR,
        written_at=AT,
    )
    assert store.value(CONTEXT_INSTANCE_SLICE, "about") == written


def test_the_last_writer_wins(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    latest = put(store, "tone", "warm", 1)

    assert store.value(CONTEXT_INSTANCE_SLICE, "tone") == latest
    assert latest.value == "warm"
    assert latest.revision == 2


def test_values_are_listed_by_key(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    put(store, "about", "tea", 1)
    put(store, "pace", "slow", 2)

    assert [value.key for value in store.values(CONTEXT_INSTANCE_SLICE)] == [
        "about",
        "pace",
        "tone",
    ]


def test_a_null_value_is_a_value(
    store: ContextRepository,
) -> None:
    put(store, "mood", None)

    held = store.value(CONTEXT_INSTANCE_SLICE, "mood")

    assert held is not None
    assert held.value is None


def test_an_unset_removes_the_value_and_is_returned(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")

    unset = store.unset_value(
        CONTEXT_INSTANCE_SLICE, "tone", written_by=BY_OPERATOR, written_at=at(1)
    )

    assert unset == ContextWrite(
        slice=CONTEXT_INSTANCE_SLICE,
        key="tone",
        kind=ContextWriteKind.UNSET,
        revision=2,
        written_by=BY_OPERATOR,
        written_at=at(1),
    )
    assert store.value(CONTEXT_INSTANCE_SLICE, "tone") is None
    assert store.values(CONTEXT_INSTANCE_SLICE) == ()


def test_an_unset_is_filed_as_the_value_it_removed_was(
    store: ContextRepository,
) -> None:
    store.set_value(
        CONTEXT_INSTANCE_SLICE,
        "about",
        "tea",
        written_by=BY_RUN,
        written_at=AT,
        compartments=("team:a",),
        sensitivity=Sensitivity.RESTRICTED,
    )

    unset = store.unset_value(CONTEXT_INSTANCE_SLICE, "about", written_by=BY_RUN, written_at=at(1))

    assert unset is not None
    assert unset.compartments == ("team:a",)
    assert unset.sensitivity is Sensitivity.RESTRICTED
    assert store.history(CONTEXT_INSTANCE_SLICE)[-1] == unset


def test_unsetting_a_key_with_no_value_writes_nothing(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")

    assert (
        store.unset_value(CONTEXT_INSTANCE_SLICE, "pace", written_by=BY_RUN, written_at=at(1))
        is None
    )
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 1
    assert len(store.history(CONTEXT_INSTANCE_SLICE)) == 1


def test_a_key_set_again_after_an_unset_holds_the_new_value(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    store.unset_value(CONTEXT_INSTANCE_SLICE, "tone", written_by=BY_RUN, written_at=at(1))
    again = put(store, "tone", "warm", 2)

    assert store.value(CONTEXT_INSTANCE_SLICE, "tone") == again
    assert again.revision == 3


# History


def test_every_write_is_kept_in_the_order_made(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    put(store, "pace", "slow", 1)
    put(store, "tone", "warm", 2)
    store.unset_value(CONTEXT_INSTANCE_SLICE, "pace", written_by=BY_OPERATOR, written_at=at(3))

    history = store.history(CONTEXT_INSTANCE_SLICE)

    assert [(item.revision, item.key, item.kind, item.value) for item in history] == [
        (1, "tone", ContextWriteKind.SET, "formal"),
        (2, "pace", ContextWriteKind.SET, "slow"),
        (3, "tone", ContextWriteKind.SET, "warm"),
        (4, "pace", ContextWriteKind.UNSET, None),
    ]
    assert [item.written_by for item in history] == [BY_RUN, BY_RUN, BY_RUN, BY_OPERATOR]
    assert [item.written_at for item in history] == [at(0), at(1), at(2), at(3)]


def test_one_keys_history_is_its_writes_alone(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    put(store, "pace", "slow", 1)
    put(store, "tone", "warm", 2)

    assert [item.value for item in store.history(CONTEXT_INSTANCE_SLICE, key="tone")] == [
        "formal",
        "warm",
    ]
    assert store.history(CONTEXT_INSTANCE_SLICE, key="mood") == ()


def test_a_slices_history_is_its_writes_alone(
    store: ContextRepository,
) -> None:
    put(store, "tone", "formal")
    put(store, "tone", "brisk", 1, slice_id=agent_slice(AGENT))

    assert [item.value for item in store.history(agent_slice(AGENT))] == ["brisk"]


def test_a_write_keeps_its_compartments_and_label(
    store: ContextRepository,
) -> None:
    store.set_value(
        CONTEXT_INSTANCE_SLICE,
        "about",
        "tea",
        written_by=BY_RUN,
        written_at=AT,
        compartments=("team:a", "everyone"),
        sensitivity=Sensitivity.PUBLIC,
    )

    (kept,) = store.history(CONTEXT_INSTANCE_SLICE)

    assert kept.compartments == ("team:a", "everyone")
    assert kept.sensitivity is Sensitivity.PUBLIC


# Refusals


def test_a_write_to_an_unknown_slice_is_refused_and_writes_nothing(
    store: ContextRepository,
) -> None:
    with pytest.raises(ValidationError, match="A context slice is `instance` or `agent:`"):
        put(store, "tone", "formal", slice_id="people")

    assert store.history("instance") == ()


def test_a_bad_key_is_refused_and_writes_nothing(
    store: ContextRepository,
) -> None:
    with pytest.raises(ValidationError, match="A context key is one line"):
        put(store, "two\nlines", "formal")

    assert store.revision(CONTEXT_INSTANCE_SLICE) == 0


def test_reading_an_unknown_slice_is_refused(
    store: ContextRepository,
) -> None:
    with pytest.raises(ValueError, match="A context slice is `instance` or `agent:`"):
        store.values("people")


# Keeping


def test_an_sqlite_context_is_kept_across_openings(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    written = put(SQLiteContextRepository(path), "tone", "formal")
    reopened = SQLiteContextRepository(path)

    assert reopened.value(CONTEXT_INSTANCE_SLICE, "tone") == written
    assert reopened.revision(CONTEXT_INSTANCE_SLICE) == 1


def test_the_repositories_open_the_context_in_their_database(
    tmp_path: Path,
) -> None:
    location = tmp_path / "azathoth.db"
    written = put(open_repositories(location).context, "tone", "formal")

    assert open_repositories(location).context.value(CONTEXT_INSTANCE_SLICE, "tone") == written


def test_the_context_tables_are_part_of_the_schema() -> None:
    assert [table.name for table in CONTEXT_TABLES] == ["context_values", "context_writes"]
    assert all(table in SCHEMA_TABLES for table in CONTEXT_TABLES)
