"""Contract tests for tool steps, before tools say what they do and what they may see.

ADR 0123 guarded every path by which a run's data reaches a model, and left
tools unguarded: a tool step receives a restricted run's data as any run's.
These tests pin how tool steps run, and how tool implementations serialize
and digest, before implementations declare their side effects and the
labels they may be given (ADR 0163): an implementation that declares
nothing must keep its document and digest, and every standard
implementation moves only with a new version. The one behaviour ADR 0163
changes is a restricted run's tool step: a tool that does not say it may be
given restricted data is now given nothing.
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
from azathoth.tools import ToolDataRefusedError, ToolImplementation, ToolStrategy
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
    [None, Sensitivity.PUBLIC, Sensitivity.INTERNAL],
)
def test_a_tool_step_runs_its_tool_for_a_run_that_is_not_restricted(
    sensitivity: Sensitivity | None,
) -> None:
    executor = RecordingExecutor()

    run = run_tool(sensitivity, executor)
    execution = run.steps[0].execution

    assert len(executor.calls) == 1
    assert execution is not None
    assert execution.output == {"echoed": {}}


def test_a_restricted_runs_tool_step_gives_a_tool_that_says_nothing_of_it_nothing() -> None:
    executor = RecordingExecutor()

    with pytest.raises(ToolDataRefusedError):
        run_tool(Sensitivity.RESTRICTED, executor)

    assert executor.calls == []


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
    ("run_workflow", "1.0.0", "process", "1.0.8"): (
        "faa5b5580db5623de838fb54598803a045b54a4399a2965c6929cb8c66271ec1"
    ),
    ("run_workflow", "1.0.0", "workflow", "1.0.0"): (
        "a1066fb49cbef24ddf2c7f6e7909375611fb3e6af9b47fac6ec2566f6e07e5b3"
    ),
    ("run_workflow", "1.1.0", "process", "1.1.1"): (
        "8a0cd3c06b8d81ad5b584be7bbc684874b8bea6e71fdafb90bc47fef81f245c7"
    ),
    ("run_workflow", "1.1.0", "workflow", "1.0.0"): (
        "e388ce5dd1cd3b46a69f6258f012637bb46edb4e3760e9a8f98567dfe7e53ecb"
    ),
    ("loop_workflow", "1.1.0", "process", "1.1.8"): (
        "53cf60e45adf64f233069eab49fbba4ab994872b85ee0981ee0b2a9d0468e93a"
    ),
    ("loop_workflow", "1.1.0", "workflow", "1.0.0"): (
        "0b8031d90d86616cd46442bc343f5afb5127c96b09309ca24e7e6d7f6dd07c2a"
    ),
    ("map_workflow", "1.0.0", "process", "1.0.3"): (
        "c52648840d3df49c5db6f9b47754a89530216cad71555ec9e4be23f36cb65539"
    ),
    ("map_workflow", "1.0.0", "workflow", "1.0.0"): (
        "c2ee3891dd5cebad391a4ed77f691f30c8979ada2d163618653fced25bd7698d"
    ),
    ("json_select", "1.0.0", "process", "1.0.1"): (
        "d7a7aa2d98cc1d97edd54810bd7d2a531c786c5e1ddac00e83d6ca22281fd610"
    ),
    ("json_object", "1.0.0", "process", "1.0.1"): (
        "dcd95ab97943783f854dafddb4d4c1d7e7e6f8901ecb38607041533f38d5a075"
    ),
    ("json_merge", "1.0.0", "process", "1.0.1"): (
        "6b3e28b87e41dfe7d8952986e19e378352d0eb5869106f370de5ab26bcaa37a8"
    ),
    ("validate_json", "1.0.0", "process", "1.0.1"): (
        "dc58d002f6a1626e49eaf0c3ef130e77a361a9266e2793d039ed8abea49d1a1d"
    ),
    ("chunk_text", "1.0.0", "process", "1.0.1"): (
        "d7bfdcdf6c1a1612515841206ea69021f30c7f2e058a39c14426bd74ec10007d"
    ),
    ("join_text", "1.0.0", "process", "1.0.1"): (
        "d40eb0d169021aa71c16d0280e47066ffd7f91bde653a2a1c370e20600143cdf"
    ),
    ("render_template", "1.0.0", "process", "1.0.1"): (
        "042547433aa2f359ad251958bfa645fd88c9e9be578413712212caa42996d238"
    ),
    ("split_s3_object", "1.0.0", "process", "1.0.1"): (
        "e0bf79e6a5f4cbcc8a9008320693d261fa9130495352cc97bd1bc40e00bfe4c0"
    ),
    ("read_s3_object", "1.0.0", "process", "1.0.1"): (
        "df0508c4e394b116284997253df373416a6f1e09185841484b80070149d6c8bb"
    ),
    ("segment_pdf", "1.0.0", "process", "1.0.1"): (
        "b484847e096dde6e1e654d9fca4abb3a94b73472e743091e6193eac99d3e4d1b"
    ),
    ("wiki_submit", "1.0.0", "wiki", "1.0.0"): (
        "facf6c877afbbafcdae17585e5c78deb4880e2f4d42cae5c975dc03a9de8cc8f"
    ),
    ("wiki_receipt", "1.0.0", "wiki", "1.0.0"): (
        "18a4f04dc0bca60a513abafc7265326add169c97f7b9b703d12cf4684b4d20f9"
    ),
    ("wiki_read", "1.0.0", "wiki", "1.0.0"): (
        "d61cc79013e0ff902d33a8493e5e9db3371db737d4f21accdfde4fd681ce39f8"
    ),
    ("wiki_page", "1.0.0", "wiki", "1.0.0"): (
        "8b3e9296cc00ba18e48fb591caabbbde9393dce704d517ea6de6fef2ab7f5c2c"
    ),
    ("wiki_recall", "1.0.0", "wiki", "1.0.0"): (
        "135b9e4d3039eb927525552fe9f9ad456d48536fb004bfb65f40271bee163d70"
    ),
    ("context_get", "1.0.0", "context", "1.0.0"): (
        "b7f5085c97688ea1ffa72588b7c30f1cc0b59a7d9b724013cd10bc37f49827d9"
    ),
    ("context_set", "1.0.0", "context", "1.0.0"): (
        "739d493ef5d98d7ed2863686552207707fa0fa85eba4e4c7de7e044628f77ae4"
    ),
}
"""Every standard implementation, by its tool, runtime and version: its digest."""


def test_every_standard_implementation_digests_as_its_version_says() -> None:
    found = {
        (document.definition.name, document.definition.version, each.runtime, each.version): (
            content_digest(each)
        )
        for document in standard_tool_documents()
        for each in document.implementations
    }

    assert found == STANDARD
