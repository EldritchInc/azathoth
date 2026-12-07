"""Contract tests for tool steps, before tools say what they do and what they may see.

ADR 0123 guarded every path by which a run's data reaches a model, and left
tools unguarded: a tool step receives a restricted run's data as any run's.
These tests pin how tool steps run, and how tool implementations serialize
and digest, before implementations declare their side effects and the
labels they may be given (ADR 0163): an implementation that declares
nothing must keep its document and digest, every standard implementation
moves only with a new version, and the one behaviour ADR 0163 changes, a
restricted run's tool step, is pinned as it is today.
"""

import asyncio
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import Context, create_input_sensitivity_event
from azathoth.revisions import content_digest
from azathoth.sensitivity import Sensitivity
from azathoth.standard import standard_tool_documents
from azathoth.strategies import StrategyMetadata
from azathoth.tools import ToolImplementation, ToolStrategy
from azathoth.workflows import (
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowMetadata,
    WorkflowRun,
    WorkflowRunner,
)

WORKFLOW_ID = UUID("81630000-0000-4000-8000-000000000001")
STEP_ID = UUID("81630000-0000-4000-8000-000000000011")
STRATEGY_ID = UUID("81630000-0000-4000-8000-000000000021")
TOOL_ID = UUID("81630000-0000-4000-8000-000000000031")
IMPLEMENTATION_ID = UUID("81630000-0000-4000-8000-000000000041")

ECHO = "import json, sys\njson.dump(json.load(sys.stdin), sys.stdout)\n"


class RecordingExecutor:
    """A tool executor that records each call, and answers with what it was given."""

    def __init__(self) -> None:
        self.calls: list[tuple[ToolImplementation, dict[str, JsonValue]]] = []

    async def execute(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Record the call and echo its inputs."""

        self.calls.append((implementation, inputs))

        return {"echoed": inputs}


def implementation(
    runtime: str = "process",
) -> ToolImplementation:
    """Return one implementation of each runtime that declares only what it must."""

    if runtime == "workflow":
        return ToolImplementation(
            id=IMPLEMENTATION_ID, tool_id=TOOL_ID, tool_version="1.0.0", runtime=runtime
        )

    return ToolImplementation(
        id=IMPLEMENTATION_ID,
        tool_id=TOOL_ID,
        tool_version="1.0.0",
        runtime=runtime,
        source=ECHO,
        command=("python",) if runtime == "process" else None,
    )


def run_tool(
    sensitivity: Sensitivity | None,
    executor: RecordingExecutor,
) -> WorkflowRun:
    """Run a one-step workflow whose step is a tool, its input labelled as given."""

    strategy = ToolStrategy(
        metadata=StrategyMetadata(
            id=STRATEGY_ID,
            name="echo",
            description="Echo the tool's inputs.",
            version="1.0.0",
        ),
        implementation=implementation(),
        executor=executor,
    )
    events = (
        ()
        if sensitivity is None
        else (create_input_sensitivity_event(sensitivity, producer="test"),)
    )

    return asyncio.run(
        WorkflowRunner().run(
            workflow=WorkflowCandidate(
                metadata=WorkflowMetadata(
                    id=WORKFLOW_ID,
                    name="Echo",
                    description="Run one tool.",
                    version="1.0.0",
                ),
                steps=(WorkflowCandidateStep(id=STEP_ID, strategy=strategy),),
            ),
            context=Context(events=events),
        )
    )


# How a tool step runs


@pytest.mark.parametrize(
    "sensitivity",
    [None, Sensitivity.PUBLIC, Sensitivity.INTERNAL, Sensitivity.RESTRICTED],
)
def test_a_tool_step_runs_its_tool_whatever_its_run_is_labelled(
    sensitivity: Sensitivity | None,
) -> None:
    """A restricted run's tool step runs too: tools are unguarded until ADR 0163."""

    executor = RecordingExecutor()

    run = run_tool(sensitivity, executor)
    execution = run.steps[0].execution

    assert len(executor.calls) == 1
    assert execution is not None
    assert execution.output == {"echoed": {}}


def test_a_tool_step_records_the_tool_it_ran_and_nothing_more() -> None:
    run = run_tool(None, RecordingExecutor())
    execution = run.steps[0].execution

    assert execution is not None

    (resource,) = [each for each in execution.resources if each.kind == "tool"]

    assert resource.identifier == str(IMPLEMENTATION_ID)
    assert resource.attributes == {
        "tool_id": str(TOOL_ID),
        "tool_version": "1.0.0",
        "runtime": "process",
        "implementation_digest": content_digest(implementation()),
    }


# How an implementation serializes


DECLARING_NOTHING = {
    "process": (
        ["id", "tool_id", "tool_version", "version", "runtime", "entrypoint", "source", "command"],
        "b80324fa4336927cc18249c7b0fc00017780ef45ab9a866f7db54a5eef0ff312",
    ),
    "python": (
        ["id", "tool_id", "tool_version", "version", "runtime", "entrypoint", "source"],
        "36b7e0d839d54f730630ff126d59424fd0dd31f872ea554d2ffd8fc6b0f6b52f",
    ),
    "workflow": (
        ["id", "tool_id", "tool_version", "version", "runtime", "entrypoint"],
        "ab16cab987fc5465d5d45d0e8ce2cf762ef18c7f930e48836a0cf9e1b861f191",
    ),
}
"""Each runtime's implementation declaring only what it must: its keys and its digest."""


@pytest.mark.parametrize("runtime", sorted(DECLARING_NOTHING))
def test_an_implementation_declaring_nothing_more_serializes_and_digests_as_it_always_has(
    runtime: str,
) -> None:
    keys, digest = DECLARING_NOTHING[runtime]
    found = implementation(runtime)

    assert list(found.model_dump(mode="json")) == keys
    assert content_digest(found) == digest
    assert ToolImplementation.model_validate_json(found.model_dump_json()) == found


STANDARD = {
    ("run_workflow", "process", "1.0.6"): (
        "7ed0852e757fec1bee54d4f02b419b91f38f8a2202a4058ec10a59311cdc6258"
    ),
    ("run_workflow", "workflow", "1.0.0"): (
        "b9c23103ebb1f37451cdfe4d12ed5c3c5c60500784ce9c7f201a2ff0646342dc"
    ),
    ("loop_workflow", "process", "1.1.6"): (
        "ac7a98424940dc47a1bd7dc39380ca2bfca74163effb4fe8de3c29310b0a24ca"
    ),
    ("loop_workflow", "workflow", "1.0.0"): (
        "0ab0c6beb4d199c2cff004b9d04043fbda6d1728c26ab83f072af67af1417fa3"
    ),
    ("map_workflow", "process", "1.0.1"): (
        "cbf528231c7e2d467453fc70821d043c01ec5be9a823f2fc23615891a0b3d45f"
    ),
    ("map_workflow", "workflow", "1.0.0"): (
        "68969e5a0ffd0b7b3f432b37f621ef591a8a4762ee32c8dc6a4e0a690613897f"
    ),
    ("json_select", "process", "1.0.0"): (
        "eafd8a38ea19b88d9c28de98f2835208e89d6a09f2cef7764ed24ae31a79abc8"
    ),
    ("json_object", "process", "1.0.0"): (
        "7c0eb901bda043ce122e82f594f2661074ee08e506355bda7bfb05cdcc3e232d"
    ),
    ("json_merge", "process", "1.0.0"): (
        "b1e4ccfc57bd9c363b014dd662d53428d27f901ce8dfe212f2a5b3e410263b5f"
    ),
    ("validate_json", "process", "1.0.0"): (
        "753a597aea766ad9fe841576298ff7068e83904d42f2fb1294de88e0c7ed0999"
    ),
    ("chunk_text", "process", "1.0.0"): (
        "d23fb17bd10e42285dd5731a5d6b58b5c6f9609fd91c94894c52969a97b867fa"
    ),
    ("join_text", "process", "1.0.0"): (
        "dd632308d8cff7853e18a1a2e5194014b10bed99db52a8267a4a3c80dbd9e032"
    ),
    ("render_template", "process", "1.0.0"): (
        "d932446f8c6fb32b9d2bcaf04335c5990bd25b580e27024cdca14be43fefe1fb"
    ),
    ("split_s3_object", "process", "1.0.0"): (
        "96a82c487010772a26de2b7c82f8bb07a635edc9a4f7bd393a7685996d49b57a"
    ),
    ("read_s3_object", "process", "1.0.0"): (
        "fa6b2730ee637f65dc9d2f41c7b0a3c395b7729329ef27100567b3b75af11e16"
    ),
    ("segment_pdf", "process", "1.0.0"): (
        "b3435b5d6a6a2253f3406417d690e21c3244815159ecacf1d5ed11218deb36d8"
    ),
}
"""Every standard implementation, by its tool, runtime and version: its digest."""


def test_every_standard_implementation_digests_as_its_version_says() -> None:
    found = {
        (document.definition.name, each.runtime, each.version): content_digest(each)
        for document in standard_tool_documents()
        for each in document.implementations
    }

    assert found == STANDARD
