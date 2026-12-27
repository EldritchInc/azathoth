"""Tests of the index of the agent each kept run acts for, on either database (ADR 0178).

Every run is indexed as it is saved: the agent its tree acts for, or NULL,
and its tree's root run. The index's backfill indexes the runs kept before
it existed, and pruning a run removes its row.
"""

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from azathoth import api
from azathoth.persistence import Database, Row
from azathoth.persistence.opening import open_database
from azathoth.persistence.repositories import SCHEMA_TABLES
from azathoth.workflows import RUN_AGENT_TABLES
from azathoth.workflows import run_agent_index as index
from azathoth.workflows.run_pruning import plan_pruning, prune
from tests.api.test_agent_run_listing import run
from tests.api.test_runs import COUNT_WORKFLOW_ID, FAIL_WORKFLOW_ID, stock
from tests.cli.test_keyed_invocation import cli, walkthrough
from tests.examples.test_run_workflow_examples import PARENT_WORKFLOW_ID, child_call
from tests.examples.test_word_count_messages_examples import WORKFLOW_ID as CHILD_WORKFLOW_ID

__all__ = ["walkthrough"]

LATER = datetime(2999, 1, 1, tzinfo=UTC)
"""A moment after every run a test makes finished."""


@pytest.fixture
def database(
    location: str,
) -> Iterator[Database]:
    """Return the database under the instance a test uses, closed afterwards."""

    opened = open_database(location)

    try:
        yield opened
    finally:
        opened.close()


def indexed(
    database: Database,
) -> list[Row]:
    """Return every row of the index, by run."""

    with database.transaction() as session:
        return session.fetchall(
            "SELECT run_id, agent_id, root_run_id FROM run_agents ORDER BY run_id"
        )


def forget(
    database: Database,
) -> None:
    """Remove every row of the index, as a database kept before it existed holds none."""

    with database.transaction() as session:
        session.execute("DELETE FROM run_agents")


def test_the_index_is_the_last_table_of_the_schema() -> None:
    assert SCHEMA_TABLES[-1:] == RUN_AGENT_TABLES
    assert [table.name for table in RUN_AGENT_TABLES] == ["run_agents"]


def test_every_saved_run_is_indexed_with_its_agent_or_none(
    instance: api.Azathoth,
    database: Database,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    acted = run(instance, COUNT_WORKFLOW_ID, agent.id)
    alone = run(instance, FAIL_WORKFLOW_ID)

    assert indexed(database) == sorted(
        [
            (str(acted.run_id), str(agent.id), str(acted.run_id)),
            (str(alone.run_id), None, str(alone.run_id)),
        ]
    )


def test_the_backfill_indexes_the_runs_kept_before_the_index(
    instance: api.Azathoth,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")

    for _ in range(3):
        run(instance, COUNT_WORKFLOW_ID, agent.id)

    run(instance, COUNT_WORKFLOW_ID)
    before = indexed(database)
    forget(database)
    monkeypatch.setattr(index, "BACKFILL_BATCH_SIZE", 2)

    with database.transaction() as session:
        index.RUN_AGENT_TABLES[0].backfill(  # type: ignore[misc]
            session, frozenset({"workflow_runs", "run_agents"})
        )

    assert indexed(database) == before
    assert len(before) == 4


def test_the_backfill_finds_nothing_to_do_once_every_run_is_indexed(
    instance: api.Azathoth,
    database: Database,
) -> None:
    stock(instance)
    run(instance, COUNT_WORKFLOW_ID)
    before = indexed(database)

    with database.transaction() as session:
        index.RUN_AGENT_TABLES[0].backfill(  # type: ignore[misc]
            session, frozenset({"workflow_runs", "run_agents"})
        )

    assert indexed(database) == before


def test_the_backfill_waits_for_the_runs_table(
    instance: api.Azathoth,
    database: Database,
) -> None:
    stock(instance)
    run(instance, COUNT_WORKFLOW_ID)
    forget(database)

    with database.transaction() as session:
        index.RUN_AGENT_TABLES[0].backfill(session, frozenset({"run_agents"}))  # type: ignore[misc]

    assert indexed(database) == []


def test_an_sqlite_file_is_indexed_when_it_is_next_opened(
    tmp_path: Path,
) -> None:
    path = tmp_path / "azathoth.db"
    sqlite3.connect(path).close()

    with api.open(path) as instance:
        stock(instance)
        agent = instance.agents.create("Archivist")
        acted = run(instance, COUNT_WORKFLOW_ID, agent.id)

    database = open_database(path)

    try:
        forget(database)
    finally:
        database.close()

    with api.open(path) as instance:
        assert [summary.run_id for summary in instance.runs.list(agent_id=agent.id)] == [
            acted.run_id
        ]


def test_pruning_a_run_removes_its_row(
    instance: api.Azathoth,
    database: Database,
) -> None:
    stock(instance)
    agent = instance.agents.create("Archivist")
    run(instance, COUNT_WORKFLOW_ID, agent.id)
    database.initialize(SCHEMA_TABLES)

    assert prune(database, plan_pruning(database, LATER)) == 1
    assert indexed(database) == []
    assert instance.runs.list(agent_id=agent.id) == ()


def test_a_child_is_indexed_under_its_roots_agent_and_root(
    walkthrough: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(walkthrough) as instance:
        agent = instance.agents.create("Archivist")

    status, _, err = cli(
        capsys,
        "workflow",
        "run",
        str(PARENT_WORKFLOW_ID),
        "--input",
        child_call(CHILD_WORKFLOW_ID, "the old ones wait"),
        "--agent",
        str(agent.id),
        "--output",
        "result",
    )

    assert status == 0, err

    database = open_database(walkthrough)

    try:
        with api.open(walkthrough) as instance:
            (parent,) = instance.runs.list(PARENT_WORKFLOW_ID)
            (child,) = instance.runs.list(CHILD_WORKFLOW_ID)

        assert indexed(database) == sorted(
            [
                (str(parent.run_id), str(agent.id), str(parent.run_id)),
                (str(child.run_id), str(agent.id), str(parent.run_id)),
            ]
        )
    finally:
        database.close()
