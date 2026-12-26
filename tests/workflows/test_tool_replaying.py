"""Tests that a tool step replays a replayable tool's recorded outputs (ADR 0177).

A tool step that names `replay`, run by a runner that replays, is given one
of the outputs found under its tool's key with probability n/(slots+1),
read from the evidence of the run that holds it, instead of running the
tool. Production, labels, eviction, retries and `latest` and `off` work as
they do for a step that asks a model. A step whose tool is not replayable
never replays, and one naming `replay` for such a tool is refused when its
candidate is made.
"""

from collections.abc import Callable
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.context import Context
from azathoth.prompting import ReplaySettings
from azathoth.providers import LanguageModelRegistry, ModelCatalog
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import ReplayOrigin, StrategyMetadata, StrategyOutcome
from azathoth.tools import (
    PythonToolExecutor,
    ToolImplementation,
    ToolStrategy,
)
from azathoth.tools.dispatch import RuntimeToolExecutor
from azathoth.workflows import (
    ReplayMode,
    ReplaySource,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowGenerationError,
    WorkflowInputBinding,
    WorkflowMetadata,
    WorkflowRetryPolicy,
    WorkflowRun,
    WorkflowStepSpecification,
    WorkflowValueBinding,
    WorkflowValueReference,
)
from tests.model_authorization import generate_workflow_candidate
from tests.workflows import test_tool_generation as generation
from tests.workflows.test_replaying import NEVER, Replays, labelled

WORKFLOW_ID = UUID("c1770000-0000-4000-8000-000000000201")

TEXT_STEP_ID = UUID("c1770000-0000-4000-8000-000000000202")

TOOL_STEP_ID = UUID("c1770000-0000-4000-8000-000000000203")

TOOL_ID = UUID("c1770000-0000-4000-8000-000000000204")

DIGEST = "e" * 64


class Counting(RuntimeToolExecutor):
    """Run python tools in process, counting how often a tool is run."""

    def __init__(self) -> None:
        super().__init__({"python": PythonToolExecutor()})
        self.calls = 0

    async def execute(
        self,
        implementation: ToolImplementation,
        inputs: dict[str, JsonValue],
    ) -> dict[str, JsonValue]:
        """Run the tool, counting the run."""

        self.calls += 1

        return await super().execute(implementation, inputs)


class Saying:
    """A step that says a text, for the tool step after it to count."""

    def __init__(
        self,
        text: str,
    ) -> None:
        self._text = text

    @property
    def metadata(self) -> StrategyMetadata:
        """Return the step's metadata."""

        return StrategyMetadata(
            id=TEXT_STEP_ID, name="say", description="Say a text.", version="1.0.0"
        )

    async def run(self, _context: Context) -> StrategyOutcome:
        """Say the text."""

        return StrategyOutcome(output={"text": self._text})


def counting(
    *,
    replayable: bool = True,
) -> ToolImplementation:
    """Return a python implementation counting words, replayable unless told otherwise."""

    return ToolImplementation(
        id=UUID("c1770000-0000-4000-8000-000000000205"),
        tool_id=TOOL_ID,
        tool_version="1.0.0",
        runtime="python",
        source="def run(text):\n    return {'word_count': len(text.split())}\n",
        side_effects=(),
        data_labels=tuple(Sensitivity),
        replayable=replayable,
    )


def candidate(
    executor: Counting,
    text: str = "one two three",
    *,
    replay: ReplaySettings | None = ReplaySettings(slots=9),  # noqa: B008
    replayable: bool = True,
    attempts: int = 1,
) -> WorkflowCandidate:
    """Return a workflow saying a text, then counting its words with the tool."""

    tool = ToolStrategy(
        metadata=StrategyMetadata(
            id=TOOL_ID, name="word_count", description="Count words.", version="1.0.0"
        ),
        implementation=counting(replayable=replayable),
        executor=executor,
    )

    return WorkflowCandidate(
        metadata=WorkflowMetadata(id=WORKFLOW_ID, name="counts", description="A workflow."),
        steps=(
            WorkflowCandidateStep(
                id=TEXT_STEP_ID,
                strategy=Saying(text),
                outputs=(WorkflowValueBinding(name="text", path=("text",)),),
            ),
            WorkflowCandidateStep(
                id=TOOL_STEP_ID,
                strategy=tool,
                depends_on=(TEXT_STEP_ID,),
                inputs=(
                    WorkflowInputBinding(
                        name="text",
                        source=WorkflowValueReference(producer_step_id=TEXT_STEP_ID, name="text"),
                    ),
                ),
                outputs=(WorkflowValueBinding(name="word_count", path=("word_count",)),),
                replay=replay,
                definition_digest=DIGEST,
                retry_policy=WorkflowRetryPolicy(max_attempts=attempts),
            ),
        ),
    )


def counted(
    run: WorkflowRun,
) -> tuple[JsonValue, ReplayOrigin | None]:
    """Return what the tool step output, and where it was replayed from, if it was."""

    step = next(step for step in run.steps if step.step_id == TOOL_STEP_ID)

    assert step.execution is not None
    assert step.execution.metrics is not None

    return step.execution.output, step.execution.metrics.replayed_from


def run_of(
    replays: Replays,
    workflow: WorkflowCandidate,
    *,
    source: ReplaySource = ReplaySource.CONFIGURED,
    draw: Callable[[int], int] | None = None,
    context: Context | None = None,
    mode: ReplayMode = ReplayMode.SLOTS,
) -> WorkflowRun:
    """Run a workflow through the replays, always replaying unless told how to draw."""

    if draw is None:
        return replays.run(workflow, source=source, context=context, mode=mode)

    return replays.run(workflow, source=source, draw=draw, context=context, mode=mode)


def test_a_tool_step_is_given_a_recorded_output_instead_of_running_its_tool() -> None:
    replays = Replays()
    executor = Counting()
    first = run_of(replays, candidate(executor))
    second = run_of(replays, candidate(executor))

    assert executor.calls == 1
    assert counted(first) == ({"word_count": 3}, None)
    assert counted(second) == (
        {"word_count": 3},
        ReplayOrigin(run_id=first.id, step_id=TOOL_STEP_ID),
    )
    assert second.succeeded


def test_a_tool_given_other_inputs_runs() -> None:
    replays = Replays()
    executor = Counting()
    run_of(replays, candidate(executor))
    other = run_of(replays, candidate(executor, "one two"))

    assert executor.calls == 2
    assert counted(other) == ({"word_count": 2}, None)


def test_a_tool_step_runs_fresh_as_its_draw_says_and_records_each_output() -> None:
    replays = Replays()
    executor = Counting()
    run_of(replays, candidate(executor), draw=NEVER)
    run_of(replays, candidate(executor, replay=ReplaySettings(slots=4)), draw=NEVER)

    assert executor.calls == 2
    assert replays.drawn == [5]


def test_a_retry_after_a_replayed_output_runs_its_tool() -> None:
    replays = Replays()
    executor = Counting()
    run_of(replays, candidate(executor))
    run_of(replays, candidate(executor, attempts=2))

    assert executor.calls == 1


def test_a_tool_that_is_not_replayable_never_replays() -> None:
    replays = Replays()
    executor = Counting()
    run_of(replays, candidate(executor, replayable=False))
    again = run_of(replays, candidate(executor, replayable=False))

    step = next(step for step in again.steps if step.step_id == TOOL_STEP_ID)

    assert executor.calls == 2
    assert counted(again)[1] is None
    assert step.execution is not None
    assert step.execution.metrics is not None
    assert step.execution.metrics.replay_key is None


def test_a_production_run_is_given_only_productions_outputs() -> None:
    replays = Replays()
    executor = Counting()
    run_of(replays, candidate(executor))
    production = run_of(replays, candidate(executor), source=ReplaySource.PRODUCTION)
    again = run_of(replays, candidate(executor), source=ReplaySource.PRODUCTION)

    assert counted(production)[1] is None
    assert counted(again)[1] == ReplayOrigin(run_id=production.id, step_id=TOOL_STEP_ID)
    assert executor.calls == 2


def test_a_run_is_never_given_an_output_more_sensitive_than_it_is() -> None:
    replays = Replays()
    executor = Counting()
    restricted = run_of(replays, candidate(executor), context=labelled(Sensitivity.RESTRICTED))
    internal = run_of(replays, candidate(executor))
    again = run_of(replays, candidate(executor), context=labelled(Sensitivity.RESTRICTED))

    assert restricted.succeeded
    assert counted(internal)[1] is None
    assert counted(again)[1] is not None
    assert executor.calls == 2


def test_an_evicted_runs_output_is_not_given() -> None:
    replays = Replays()
    executor = Counting()
    first = run_of(replays, candidate(executor))
    replays.answers.evict_run(first.id)
    again = run_of(replays, candidate(executor))

    assert counted(again)[1] is None
    assert executor.calls == 2


def test_a_run_told_latest_is_given_the_latest_output_and_off_runs_the_tool() -> None:
    replays = Replays()
    executor = Counting()
    first = run_of(replays, candidate(executor, replay=None))
    latest = run_of(replays, candidate(executor, replay=None), mode=ReplayMode.LATEST)
    off = run_of(replays, candidate(executor), mode=ReplayMode.OFF)

    assert counted(latest)[1] == ReplayOrigin(run_id=first.id, step_id=TOOL_STEP_ID)
    assert counted(off)[1] is None
    assert executor.calls == 2


# Making a candidate


def tool_step(
    *,
    replay: ReplaySettings | None,
) -> WorkflowStepSpecification:
    """Return the generation tests' tool step, naming how it replays."""

    (step,) = generation.create_specification().steps

    return step.model_copy(update={"replay": replay})


def generated(
    implementation: ToolImplementation,
    *,
    replay: ReplaySettings | None = ReplaySettings(slots=3),  # noqa: B008
) -> WorkflowCandidate:
    """Make a candidate of the generation tests' workflow, its tool resolved as given."""

    specification = generation.create_specification()
    specification = specification.model_copy(update={"steps": (tool_step(replay=replay),)})

    return generate_workflow_candidate(
        specification,
        ModelCatalog(),
        LanguageModelRegistry(models={}),
        tool_resolver=generation.create_tool_resolver(),
        tool_implementation_resolver=generation.create_implementation_resolver(implementation),
    )


def test_a_step_replaying_a_replayable_tool_carries_how_it_replays() -> None:
    replayable = generation.create_implementation().model_copy(
        update={"side_effects": (), "replayable": True}
    )
    (step,) = generated(replayable).steps

    assert step.replay == ReplaySettings(slots=3)
    assert isinstance(step.strategy, ToolStrategy)


def test_a_step_replaying_a_tool_that_is_not_replayable_is_refused() -> None:
    plain = generation.create_implementation()

    with pytest.raises(
        WorkflowGenerationError,
        match=(
            f"^Workflow step {generation.STEP_ID} replays its tool's outputs, but implementation "
            f"{plain.id} of tool word_count is not replayable.$"
        ),
    ):
        generated(plain)

    (step,) = generated(plain, replay=None).steps

    assert step.replay is None
