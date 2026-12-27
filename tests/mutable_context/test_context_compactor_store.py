"""Tests for keeping every naming of the context's compactor (ADR 0176).

A naming names a workflow and a clearing names none. Every one is kept, in
the order made, with who made it and when; what is named now is the latest.
"""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.mutable_context import (
    COMPACTION_TABLES,
    ContextCompactorSetting,
    ContextWorkflows,
    InMemoryContextWorkflows,
    SQLiteContextWorkflows,
)
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories
from azathoth.workflows import RUN_AGENT_TABLES

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

COMPACTOR = UUID("c1760000-0000-4000-8000-000000000101")

ANOTHER = UUID("c1760000-0000-4000-8000-000000000102")


@pytest.fixture(params=["memory", "sqlite"])
def workflows(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[ContextWorkflows]:
    """Return an empty store of namings, in memory and in SQLite in turn."""

    if request.param == "memory":
        yield InMemoryContextWorkflows()
    else:
        yield SQLiteContextWorkflows(tmp_path / "azathoth.db")


def naming(
    workflow_id: UUID | None,
    minutes: int = 0,
) -> ContextCompactorSetting:
    """Return a naming, or a clearing, by Eris at noon plus some minutes."""

    return ContextCompactorSetting(
        workflow_id=workflow_id, set_by="Eris", set_at=AT + timedelta(minutes=minutes)
    )


def test_nothing_is_named_until_a_compactor_is(
    workflows: ContextWorkflows,
) -> None:
    assert workflows.current() is None
    assert workflows.history() == ()


def test_the_latest_naming_is_what_is_named_and_every_one_is_kept(
    workflows: ContextWorkflows,
) -> None:
    workflows.record(naming(COMPACTOR))
    workflows.record(naming(ANOTHER, 1))

    current = workflows.current()

    assert current is not None
    assert current.workflow_id == ANOTHER
    assert [setting.workflow_id for setting in workflows.history()] == [COMPACTOR, ANOTHER]


def test_a_clearing_names_nothing_and_is_kept(
    workflows: ContextWorkflows,
) -> None:
    workflows.record(naming(COMPACTOR))
    workflows.record(naming(None, 1))

    assert workflows.current() is None
    assert [setting.workflow_id for setting in workflows.history()] == [COMPACTOR, None]

    workflows.record(naming(COMPACTOR, 2))

    assert workflows.current() == naming(COMPACTOR, 2)


def test_when_it_was_named_is_kept_in_utc() -> None:
    eastern = timezone(timedelta(hours=-5))
    setting = ContextCompactorSetting(workflow_id=COMPACTOR, set_at=AT.astimezone(eastern))

    assert setting.set_at.utcoffset() == timedelta(0)
    assert setting.set_at == AT
    assert setting.set_by is None


def test_an_instance_opens_its_compactor_and_its_schema_has_its_table(
    tmp_path: Path,
) -> None:
    repositories = open_repositories(tmp_path / "azathoth.db")
    repositories.context_workflows.record(naming(COMPACTOR))

    reopened = open_repositories(tmp_path / "azathoth.db").context_workflows.current()

    assert reopened == naming(COMPACTOR)
    assert [table.name for table in COMPACTION_TABLES] == [
        "context_workflows",
        "context_compactions",
        "context_compaction_attempts",
    ]
    assert (
        SCHEMA_TABLES[-len(COMPACTION_TABLES) - len(RUN_AGENT_TABLES) : -len(RUN_AGENT_TABLES)]
        == COMPACTION_TABLES
    )
