"""Tests for the two versions of `run_workflow` the library ships (Azathoth 1.7.6).

1.0.0 gives its child 55 seconds and takes nothing but the call, so every
workflow that names it runs as it did. 1.1.0 takes `child_timeout_seconds`
too, for a child whose model thinks before it answers, within its own
timeout less a margin. Both are installed side by side, each with
implementations of its own, and both grant a child the model timeout its
parent was given. In Azathoth 1.8 each also has a workflow implementation,
which runs the child in its parent's process (ADR 0159) and gives it the
same time.

The children are the `map_workflow` tests' probe: a one-step workflow that
echoes its item, after sleeping as long as the item asks. `run_workflow`
returns the child's result under `result`.
"""

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.cli import main
from azathoth.persistence.repositories import open_repositories
from azathoth.standard import standard_tool_documents
from azathoth.tools import (
    PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE,
    WORKFLOW_TOOL_RUNTIME,
    SQLiteToolRepository,
    decode_tool_document,
)
from tests.standard.harness import (
    process_implementation,
    run_standard_tool,
    standard_document,
    standard_implementation,
    standard_source,
    standard_tool_failure,
)
from tests.standard.test_map_workflow import (
    CHILD_WORKFLOW_ID,
    WORKFLOW_INPUT,
    import_document,
    step_document,
)

PROJECT_ROOT = Path(__file__).parents[2]

SHIPPED_1_7_5 = PROJECT_ROOT / "tests" / "fixtures" / "standard" / "run-workflow-1.0.6.json"

PARENT_WORKFLOW_ID = "c1a00000-0000-4000-8000-000000000041"

RUN_STEP_ID = "c1a00000-0000-4000-8000-000000000042"


def call(
    value: JsonValue,
    *,
    sleep: float = 0,
) -> dict[str, JsonValue]:
    """Return a call of the probe child, which echoes the value after sleeping."""

    return {
        "workflow_id": CHILD_WORKFLOW_ID,
        "input": {"item": {"value": value, "sleep": sleep}, "index": 0},
    }


def parent_workflow(
    child_timeout_seconds: float,
    runtime: str | None = "process",
) -> dict[str, object]:
    """Return a parent whose one step runs the probe child with `run_workflow` 1.1.0.

    A step naming no runtime runs its child in its own process (ADR 0159).
    """

    requirement = {"name": "run_workflow", "version": "1.1.0"}

    if runtime is not None:
        requirement["runtime"] = runtime

    return {
        "metadata": {
            "id": PARENT_WORKFLOW_ID,
            "name": "run the probe",
            "description": "Run the probe child once, for as long as the step says.",
            "version": "1.0.0",
        },
        "steps": [
            step_document(
                RUN_STEP_ID,
                requirement,
                [
                    {"name": "call", "source": WORKFLOW_INPUT},
                    {
                        "name": "child_timeout_seconds",
                        "source": {"value": child_timeout_seconds},
                    },
                ],
                "result",
            )
        ],
        "result": {"name": "result"},
    }


@pytest.fixture
def database(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> Path:
    """Return a fresh database with the probe child deployed."""

    from tests.standard.test_map_workflow import deploy_probe

    return deploy_probe(monkeypatch, tmp_path, capsys)


# What ships


def test_both_versions_are_the_one_tool_each_with_an_implementation_of_its_own() -> None:
    first = standard_document("run_workflow", "1.0.0")
    second = standard_document("run_workflow", "1.1.0")
    old = process_implementation(first)
    new = process_implementation(second)

    assert first.definition.id == second.definition.id
    assert (old.tool_version, old.version) == ("1.0.0", "1.0.8")
    assert (new.tool_version, new.version) == ("1.1.0", "1.1.1")
    assert new.id == UUID("c1000000-0000-4000-8000-000000000021")
    assert new.id != old.id
    assert new.environment == old.environment


def test_both_versions_run_their_child_in_process_too() -> None:
    first = standard_document("run_workflow", "1.0.0")
    second = standard_document("run_workflow", "1.1.0")
    _, old = first.implementations
    _, new = second.implementations

    assert (old.id, new.id) == (
        UUID("c1000000-0000-4000-8000-000000000016"),
        UUID("c1000000-0000-4000-8000-000000000017"),
    )

    for implementation, timeout in ((old, 60.0), (new, 86400.0)):
        assert implementation.runtime == WORKFLOW_TOOL_RUNTIME
        assert implementation.entrypoint == "run"
        assert implementation.timeout_seconds == timeout
        assert implementation.environment == ()


def test_1_0_takes_only_the_call_and_still_gives_its_child_55_seconds() -> None:
    shipped = decode_tool_document(SHIPPED_1_7_5.read_text(encoding="utf-8"))
    current = standard_document("run_workflow", "1.0.0")
    implementation = process_implementation(current)
    (previous,) = shipped.implementations

    assert current.definition == shipped.definition
    assert implementation.timeout_seconds == 60.0
    assert implementation.source == previous.source
    assert "CHILD_TIMEOUT_SECONDS = 55" in standard_source("run_workflow", "1.0.0")


def test_1_1_takes_the_call_and_how_long_its_child_may_take_and_nothing_else() -> None:
    schema = standard_document("run_workflow", "1.1.0").definition.input_schema.json_schema
    properties = schema["properties"]

    assert isinstance(properties, dict)
    assert sorted(properties) == ["call", "child_timeout_seconds"]
    assert properties["child_timeout_seconds"] == {"type": "number", "exclusiveMinimum": 0}
    assert schema["required"] == ["call"]
    assert schema["additionalProperties"] is False


def test_1_1_declares_a_day_so_its_childs_own_timeout_is_the_one_that_matters() -> None:
    assert standard_implementation("run_workflow", "1.1.0").timeout_seconds == 86400.0


def test_installing_puts_both_versions_side_by_side(
    database: Path,
) -> None:
    repository = SQLiteToolRepository(database)

    for document in standard_tool_documents():
        if document.definition.name != "run_workflow":
            continue

        latest = repository.latest_document_revision(
            document.definition.id, document.definition.version
        )
        assert latest is not None
        assert latest.document == document

        for implementation in document.implementations:
            assert repository.get_implementation(implementation.id) == implementation


# Running a child


@pytest.mark.parametrize("version", ("1.0.0", "1.1.0"))
def test_both_versions_return_the_childs_result(
    database: Path,
    version: str,
) -> None:
    assert run_standard_tool("run_workflow", {"call": call("one")}, version) == {
        "result": {"value": "one", "index": 0}
    }


def test_1_1_gives_a_child_as_long_as_the_step_says(
    database: Path,
) -> None:
    output = run_standard_tool(
        "run_workflow", {"call": call("slow", sleep=2), "child_timeout_seconds": 30}, "1.1.0"
    )

    assert output == {"result": {"value": "slow", "index": 0}}


def test_1_1_stops_a_child_that_outlasts_the_time_the_step_gives_it(
    database: Path,
) -> None:
    status, message = standard_tool_failure(
        "run_workflow",
        {"call": call("slow", sleep=5), "child_timeout_seconds": 1},
        "1.1.0",
    )

    assert (status, message) == (
        3,
        f"Child workflow {CHILD_WORKFLOW_ID} timed out after 1 seconds.",
    )


@pytest.mark.parametrize("given", (0, -1, True, "ten", None))
def test_1_1_refuses_a_child_timeout_that_is_not_seconds_above_zero(
    database: Path,
    given: JsonValue,
) -> None:
    status, message = standard_tool_failure(
        "run_workflow", {"call": call("one"), "child_timeout_seconds": given}, "1.1.0"
    )

    assert (status, message) == (1, "child_timeout_seconds must be a positive number.")
    assert open_repositories(database).invocations.invocations() == ()


def test_1_1_refuses_a_child_timeout_longer_than_its_own_less_the_margin(
    tmp_path: Path,
) -> None:
    script = tmp_path / "run_workflow.py"
    script.write_text(standard_source("run_workflow", "1.1.0"), encoding="utf-8")

    completed = subprocess.run(
        [sys.executable, str(script)],
        input=json.dumps({"call": call("one"), "child_timeout_seconds": 100}).encode("utf-8"),
        capture_output=True,
        env={**os.environ, PROCESS_TOOL_TIMEOUT_ENVIRONMENT_VARIABLE: "60.0"},
        check=False,
    )

    assert completed.returncode == 1
    assert completed.stderr.decode("utf-8") == (
        "child_timeout_seconds of 100 exceeds the tool's timeout of 60 seconds "
        "less a 5-second margin."
    )


@pytest.mark.parametrize("runtime", ["process", None], ids=["in-a-process", "in-process"])
def test_a_step_names_1_1_and_gives_its_child_the_time_it_says(
    database: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    runtime: str | None,
) -> None:
    import_document(capsys, tmp_path, "workflow", parent_workflow(30, runtime))

    status = main(
        (
            "workflow",
            "run",
            PARENT_WORKFLOW_ID,
            "--input",
            json.dumps(call("from a step", sleep=1)),
            "--output",
            "result",
        )
    )
    captured = capsys.readouterr()

    assert status == 0, captured.err
    assert json.loads(captured.out) == {"value": "from a step", "index": 0}

    repositories = open_repositories(database)
    (parent,) = repositories.runs.runs_for_workflow(UUID(PARENT_WORKFLOW_ID))
    (child,) = repositories.run_children.children_of(parent.id)

    assert child.parent_step_id == UUID(RUN_STEP_ID)


# Documentation

STANDARD_README = PROJECT_ROOT / "src" / "azathoth" / "standard" / "README.md"


def test_the_readme_documents_both_versions_and_the_child_timeout() -> None:
    text = " ".join(STANDARD_README.read_text(encoding="utf-8").split())

    assert "### run_workflow" in text
    assert "1.0.0 gives the child 55 seconds" in text
    assert '"child_timeout_seconds": 900' in text
    assert (
        "| `child_timeout_seconds` | 55 | How long the child may take, within the tool's "
        "timeout less 5 seconds; 1.1.0 only. |" in text
    )
