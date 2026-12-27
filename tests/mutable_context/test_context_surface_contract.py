"""Contract tests pinning what the mutable context is before compaction changes it.

Context compaction (ADR 0176) adds a compactor workflow the instance names,
compactions kept beside the writes, folding superseded writes away, and
pruning a tree's slice with its runs. These tests pin what a value and a
write hold, the tables they are kept in, that every write is kept, what
the service API's context answers and which actions it is, the `context`
commands, the actions of high privilege, and what pruning a run removes,
so that every change to them is a deliberate one. Naming the compactor
and compacting (ADR 0176) added their calls, their commands and a seventh
action of high privilege on purpose, and folding and pruning a tree's slice
let a superseded write, and a pruned tree's slice, be removed.
"""

import re
from argparse import ArgumentParser, _SubParsersAction
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.api.calls import SERVICE_CALLS
from azathoth.api.context import MutableContext
from azathoth.cli.parsing import build_parser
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
    run_slice,
)
from azathoth.persistence import Table
from azathoth.remote import Action, AuditEventKind
from azathoth.remote.seams import HIGH_PRIVILEGE_ACTIONS
from azathoth.workflows.run_pruning import REMOVED_WITH_A_RUN, REMOVED_WITH_A_TREE

AT = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

WRITER = ContextWriter.of_run(UUID("c1760000-0000-4000-8000-000000000001"))

VALUE_FIELDS = (
    "slice",
    "key",
    "compartments",
    "sensitivity",
    "revision",
    "written_by",
    "written_at",
    "value",
)
"""What a key's value holds."""

WRITE_FIELDS = (
    "slice",
    "key",
    "compartments",
    "sensitivity",
    "revision",
    "written_by",
    "written_at",
    "kind",
    "value",
)
"""What a write holds."""

WRITE_KINDS = ("set", "unset")
"""Every kind of write."""

CONTEXT_COLUMNS = {
    "context_values": ("slice", "key", "revision", "document"),
    "context_writes": ("slice", "revision", "key", "kind", "written_at", "document"),
}
"""The columns a context is kept in."""

REPOSITORY_OPERATIONS = (
    "revision",
    "set_value",
    "unset_value",
    "value",
    "values",
    "history",
    "fold",
)
"""What a context's store does: only folding removes a write, and only one superseded."""

CONTEXT_OPERATIONS = (
    "list",
    "get",
    "set",
    "unset",
    "history",
    "compactor",
    "set_compactor",
    "clear_compactor",
    "compact",
)
"""What the service API's context does."""

READ = ((Action.READ_CONTEXT,), (AuditEventKind.CONTEXT_READ, AuditEventKind.RESTRICTED_READ))

CONTEXT_CALLS = {
    "context.list": READ,
    "context.get": READ,
    "context.set": ((Action.WRITE_CONTEXT,), (AuditEventKind.CONTEXT_SET,)),
    "context.unset": ((Action.WRITE_CONTEXT,), (AuditEventKind.CONTEXT_UNSET,)),
    "context.history": READ,
    "context.compactor": ((Action.READ_CONTEXT,), (AuditEventKind.CONTEXT_READ,)),
    "context.set_compactor": ((Action.COMPACT_CONTEXT,), (AuditEventKind.CONTEXT_COMPACTOR_SET,)),
    "context.clear_compactor": (
        (Action.COMPACT_CONTEXT,),
        (AuditEventKind.CONTEXT_COMPACTOR_CLEARED,),
    ),
    "context.compact": (
        (Action.COMPACT_CONTEXT,),
        (AuditEventKind.CONTEXT_COMPACTED, AuditEventKind.RESTRICTED_READ),
    ),
}
"""Every call of the service API's context, with its actions and what it audits."""

CONTEXT_COMMANDS = ("list", "show", "set", "unset", "history", "compact", "fold", "compactor")
"""Every `azathoth context` command."""

HIGH_PRIVILEGE = {
    Action.IMPORT_PROCESS_TOOL,
    Action.TOOL_FROM_MCP,
    Action.INSTALL_STANDARD_TOOLS,
    Action.READ_RESTRICTED,
    Action.COMPACT_CONTEXT,
    Action.MANAGE_AGENTS,
    Action.MANAGE_TOKENS,
}
"""The actions of high privilege."""

PRUNED_WITH_A_RUN = (
    ("workflow_runs", "run_id"),
    ("run_agents", "run_id"),
    ("run_journal", "run_id"),
    ("run_leases", "run_id"),
    ("run_children", "child_run_id"),
    ("workflow_run_evaluations", "run_id"),
    ("replay_answers", "run_id"),
    ("replay_evicted_runs", "run_id"),
    ("wiki_run_memory", "root_run_id"),
    ("wiki_evidence", "root_run_id"),
    ("wiki_submission_keys", "root_run_id"),
)
"""What pruning a run removes with it by its ID; its tree's slice goes by the slice's name."""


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


def columns(
    tables: Sequence[Table],
) -> dict[str, tuple[str, ...]]:
    """Return each table's columns, in the order its statement declares them."""

    declared: dict[str, tuple[str, ...]] = {}

    for table in tables:
        statement = next(statement for statement in table.statements if "CREATE TABLE" in statement)
        body = statement.split("(", 1)[1].rsplit(")", 1)[0]
        declared[table.name] = tuple(
            match.group(1)
            for line in body.splitlines()
            if (match := re.match(r"\s*([a-z_]+)\s+[A-Z]", line)) is not None
        )

    return declared


def operations(
    kind: type,
) -> tuple[str, ...]:
    """Return a class's public operations, in the order it declares them."""

    return tuple(
        name for name, member in vars(kind).items() if callable(member) and not name.startswith("_")
    )


def commands(
    parser: ArgumentParser,
    command: str,
) -> tuple[str, ...]:
    """Return the actions one command of the parser takes, in the order it adds them."""

    (top,) = (action for action in parser._actions if isinstance(action, _SubParsersAction))
    (actions,) = (
        action for action in top.choices[command]._actions if isinstance(action, _SubParsersAction)
    )

    return tuple(actions.choices)


def test_a_value_and_a_write_hold_what_they_hold_today() -> None:
    assert tuple(ContextValue.model_fields) == VALUE_FIELDS
    assert tuple(ContextWrite.model_fields) == WRITE_FIELDS
    assert tuple(kind.value for kind in ContextWriteKind) == WRITE_KINDS
    assert columns(CONTEXT_TABLES) == CONTEXT_COLUMNS


def test_a_contexts_store_keeps_every_write_until_it_is_folded(
    store: ContextRepository,
) -> None:
    for minute in range(5):
        store.set_value(
            CONTEXT_INSTANCE_SLICE,
            "tone",
            f"draft {minute}",
            written_by=WRITER,
            written_at=AT + timedelta(minutes=minute),
        )

    store.unset_value(
        CONTEXT_INSTANCE_SLICE, "tone", written_by=WRITER, written_at=AT + timedelta(minutes=5)
    )
    store.set_value(
        CONTEXT_INSTANCE_SLICE,
        "tone",
        "final",
        written_by=WRITER,
        written_at=AT + timedelta(minutes=6),
    )

    history = store.history(CONTEXT_INSTANCE_SLICE)

    assert operations(ContextRepository) == REPOSITORY_OPERATIONS
    assert [write.revision for write in history] == [1, 2, 3, 4, 5, 6, 7]
    assert [write.kind.value for write in history] == ["set"] * 5 + ["unset", "set"]
    assert store.revision(CONTEXT_INSTANCE_SLICE) == 7
    assert [value.value for value in store.values(CONTEXT_INSTANCE_SLICE)] == ["final"]


def test_a_trees_slice_is_kept_beside_the_instances_and_the_agents(
    store: ContextRepository,
) -> None:
    root = UUID("c1760000-0000-4000-8000-000000000002")
    agent = UUID("c1760000-0000-4000-8000-000000000003")

    for slice_id in (CONTEXT_INSTANCE_SLICE, agent_slice(agent), run_slice(root)):
        store.set_value(slice_id, "tone", slice_id, written_by=WRITER, written_at=AT)

    assert len(store.history(run_slice(root))) == 1
    assert len(store.history(agent_slice(agent))) == 1


def test_the_service_apis_context_answers_what_it_answers_today() -> None:
    called = {call.name: (call.actions, call.audit) for call in SERVICE_CALLS}

    assert operations(MutableContext) == CONTEXT_OPERATIONS
    assert {name: called[name] for name in called if name.startswith("context.")} == CONTEXT_CALLS


def test_the_context_commands_are_what_they_are_today() -> None:
    assert commands(build_parser(), "context") == CONTEXT_COMMANDS


def test_seven_actions_are_of_high_privilege() -> None:
    assert set(HIGH_PRIVILEGE_ACTIONS) == HIGH_PRIVILEGE
    assert len(HIGH_PRIVILEGE_ACTIONS) == 7


def test_pruning_a_run_removes_its_trees_slice_of_the_context_alone() -> None:
    assert REMOVED_WITH_A_RUN == PRUNED_WITH_A_RUN
    assert all(not table.startswith("context_") for table, _ in REMOVED_WITH_A_RUN)
    assert REMOVED_WITH_A_TREE == ("context_values", "context_writes")
