"""Tests that every entry point records who started a tree (ADR 0165).

A tree reads the wiki as its caller: the compartment of whoever started it
and what the instance granted them. So `workflow run` and `workflow invoke`
on the command line record the author they run as, the service API the
author it was opened as, and a remote the principal it authenticated. A
child records no caller of its own: its lineage carries its root's. A tree
removed by `run prune` takes what it kept as its own memory with it.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from azathoth import api
from azathoth.cli.service import local_caller
from azathoth.context import (
    RUN_CALLER_EVENT_TYPE,
    Caller,
    LineageRun,
    LineageStep,
    WorkflowLineage,
    run_caller,
)
from azathoth.persistence import SQLiteDatabase
from azathoth.persistence.repositories import SCHEMA_TABLES, open_repositories
from azathoth.remote.calling import CallerInstances
from azathoth.wiki import SqlRunMemory, SqlWikiRepository, Submission, WikiAccess
from azathoth.workflows import create_production_invocation
from azathoth.workflows.run_pruning import plan_pruning, prune
from tests.api.test_invoke import promote
from tests.api.test_runs import COUNT_WORKFLOW_ID, stock
from tests.examples.test_word_count_benchmark_examples import run_cli
from tests.persistence.test_run_pruning import finished
from tests.wiki.test_wiki_access import step
from tests.wiki.test_wiki_shapes import claim, evidence
from tests.wiki.test_wiki_storage import ROUTE
from tests.wiki.test_wiki_tools import SUBMITTING, submission
from tests.wiki.test_wiki_tools import database as database

ADA = "Ada Lovelace <ada@example.com>"

LINEAGE = WorkflowLineage(
    parent=LineageStep(
        workflow_id=uuid4(),
        run_id=uuid4(),
        step_id=uuid4(),
        attempt=1,
    ),
    depth=1,
    root=LineageRun(workflow_id=uuid4(), run_id=uuid4()),
)
"""The lineage of a child some other run's step started."""


@pytest.fixture
def location(
    tmp_path: Path,
) -> str:
    """Return an initialized SQLite database, as `AZATHOTH_DATABASE` names it."""

    path = tmp_path / "azathoth.db"
    SQLiteDatabase(path).initialize(SCHEMA_TABLES)

    return str(path)


# What an invocation records


def test_a_production_invocation_records_its_caller_last() -> None:
    invocation = create_production_invocation(
        workflow_id=uuid4(),
        payload="one two",
        caller=Caller(principal="Ada"),
    )

    assert run_caller(invocation.initial_context) == Caller(principal="Ada")
    assert invocation.initial_context.events[-1].event_type == RUN_CALLER_EVENT_TYPE


def test_a_child_records_no_caller_of_its_own() -> None:
    child = create_production_invocation(workflow_id=uuid4(), payload=None, lineage=LINEAGE)

    assert run_caller(child.initial_context) is None
    assert local_caller(LINEAGE) is None

    with pytest.raises(ValueError, match="carries its root's"):
        create_production_invocation(
            workflow_id=uuid4(),
            payload=None,
            lineage=LINEAGE,
            caller=Caller(principal="Ada"),
        )


# The command line


def test_the_command_line_calls_as_the_author_it_runs_as(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZATHOTH_AUTHOR", ADA)

    assert local_caller(None) == Caller(principal=ADA, authenticated=False)

    monkeypatch.setenv("AZATHOTH_AUTHOR", "Ada <not an address>")

    assert local_caller(None) is None


def test_a_workflow_run_records_who_ran_it(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AZATHOTH_AUTHOR", ADA)
    run_cli(capsys, "workflow", "run", str(SUBMITTING), "--input", json.dumps(submission()))

    (run,) = open_repositories(database).runs.runs_for_workflow(SUBMITTING)

    assert run_caller(run.initial_context) == Caller(principal=ADA)


@pytest.mark.parametrize("keyed", [False, True])
def test_a_workflow_invocation_records_who_invoked_it(
    database: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    keyed: bool,
) -> None:
    monkeypatch.setenv("AZATHOTH_AUTHOR", ADA)
    run_cli(capsys, "workflow", "promote", str(SUBMITTING))
    key = ("--idempotency-key", "order-1") if keyed else ()
    run_cli(
        capsys,
        "workflow",
        "invoke",
        str(SUBMITTING),
        "--input",
        json.dumps(submission()),
        *key,
    )

    (run,) = open_repositories(database).runs.runs_for_workflow(SUBMITTING)

    assert run_caller(run.initial_context) == Caller(principal=ADA)


# The service API and a remote


def test_an_instance_runs_and_invokes_as_the_author_it_was_opened_as(
    location: str,
) -> None:
    with api.open(location, author="Eris") as instance:
        stock(instance)
        promote(location, COUNT_WORKFLOW_ID)

        ran = instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"))
        invoked = instance.runs.invoke(COUNT_WORKFLOW_ID, input="one two")

    assert invoked.invocation_id is not None

    stores = open_repositories(location)
    run = stores.runs.get(ran.run_id)
    invocation = stores.invocations.get(invoked.invocation_id)

    assert run is not None and invocation is not None
    assert run_caller(run.initial_context) == Caller(principal="Eris")
    assert run_caller(invocation.initial_context) == Caller(principal="Eris")


def test_a_remote_runs_as_the_principal_it_authenticated(
    location: str,
) -> None:
    instance = CallerInstances(open_repositories(location)).instance("Alice")
    stock(instance)

    ran = instance.runs.run(COUNT_WORKFLOW_ID, input=api.RunInput(payload="one two"))
    run = open_repositories(location).runs.get(ran.run_id)

    assert run is not None
    assert run_caller(run.initial_context) == Caller(principal="Alice", authenticated=True)


# Pruning


def test_a_pruned_tree_takes_its_own_memory_with_it(
    tmp_path: Path,
) -> None:
    held = SQLiteDatabase(tmp_path / "azathoth.db")
    held.initialize(SCHEMA_TABLES)
    old = finished(held, 1)
    new = finished(held, 20)
    memory = SqlRunMemory(held)
    access = WikiAccess(SqlWikiRepository(held), memory)

    for run in (old, new):
        access.submit(
            Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),)),
            step=step(production=False, root=run.id),
        )

    prune(held, plan_pruning(held, datetime(2026, 11, 15, tzinfo=UTC)))

    assert memory.submissions(old.id) == ()
    assert len(memory.submissions(new.id)) == 1
