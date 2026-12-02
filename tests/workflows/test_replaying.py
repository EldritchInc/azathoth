"""Tests that a run replays its model's recorded answers, and records its own (ADR 0153).

A step that replays, run by a runner that replays, is given one of the
answers found under its key with probability n/(slots+1), read from the
evidence of the run that holds it, instead of asking its model. A
production run is given only production's answers, a configured run
either, and neither an answer more sensitive than it is. A run that
succeeds records its own answers, but not those it was given again; a run
that fails, or is judged bad, gives none.
"""

import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from pydantic import JsonValue

from azathoth.api.feedback import record_feedback
from azathoth.context import Context, ContextEvent, create_input_sensitivity_event
from azathoth.persistence.repositories import open_repositories
from azathoth.prompting import (
    CitationPolicy,
    ContextPromptStrategy,
    FixedModelSelection,
    ModelBinding,
    PromptBinding,
    PromptOutputFormat,
    PromptTemplate,
    ReplayScope,
    ReplaySettings,
    prompt_replay_key,
)
from azathoth.providers import (
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelCatalog,
    ModelMetadata,
    Prompt,
)
from azathoth.sensitivity import Sensitivity
from azathoth.strategies import (
    ReplayableStrategy,
    ReplayOrigin,
    StrategyExecutionMetrics,
    StrategyMetadata,
    StrategyOutcome,
)
from azathoth.telemetry import NO_TELEMETRY
from azathoth.telemetry.runs import tracing_runner
from azathoth.workflows import (
    LATEST_IN_PRODUCTION_MESSAGE,
    InMemoryReplayAnswerRepository,
    InMemoryWorkflowRunRepository,
    RecordedAnswer,
    ReplayMode,
    ReplaySource,
    RunReplay,
    WorkflowCandidate,
    WorkflowCandidateStep,
    WorkflowMetadata,
    WorkflowRetryPolicy,
    WorkflowRun,
    WorkflowRunner,
    WorkflowSpecification,
    WorkflowStepSpecification,
    WorkflowValueBinding,
    candidate_digests,
)
from tests.model_authorization import generate_workflow_candidate
from tests.prompting import test_decision_steps as decisions
from tests.prompting.test_candidates import create_specification
from tests.workflows import test_spend_ledger as spend

KEY = "a" * 64

OTHER_KEY = "b" * 64

DIGEST = "c" * 64

OTHER_DIGEST = "d" * 64

WORKFLOW_ID = UUID("a1530000-0000-4000-8000-000000000001")

STEP_ID = UUID("a1530000-0000-4000-8000-000000000002")

FAILING_STEP_ID = UUID("a1530000-0000-4000-8000-000000000003")

ALWAYS: Callable[[int], int] = lambda _: 0  # noqa: E731
"""A draw that always chooses the latest answer found."""

NEVER: Callable[[int], int] = lambda slots: slots - 1  # noqa: E731
"""A draw that always chooses to ask the model."""


class Asking:
    """A step asking a model under one key, counting how often it asks."""

    def __init__(
        self,
        output: JsonValue = "yes",
        *,
        key: str | None = KEY,
        outputs: list[JsonValue] | None = None,
    ) -> None:
        self._outputs = list(outputs) if outputs is not None else [output]
        self._key = key
        self.calls = 0

    @property
    def metadata(self) -> StrategyMetadata:
        """Return the strategy's metadata."""

        return spend.metadata(STEP_ID)

    def replay_key(self, _context: Context) -> str | None:
        """Return the key of what the step asks."""

        return self._key

    async def run(self, _context: Context) -> StrategyOutcome:
        """Ask the model, which answers the next of its outputs."""

        output = self._outputs[min(self.calls, len(self._outputs) - 1)]
        self.calls += 1

        return StrategyOutcome(
            output=output,
            metrics=StrategyExecutionMetrics(
                provider="openrouter",
                model="acme/small",
                prompt_tokens=3,
                completion_tokens=2,
                total_tokens=5,
                latency_ms=7,
                estimated_cost_usd=0.25,
                cost_basis="billed",
                replay_key=self._key,
            ),
        )


class Failing:
    """A step that always fails."""

    @property
    def metadata(self) -> StrategyMetadata:
        """Return the strategy's metadata."""

        return spend.metadata(FAILING_STEP_ID)

    async def run(self, _context: Context) -> StrategyOutcome:
        """Fail."""

        raise RuntimeError("The tool broke.")


def candidate(
    strategy: Asking,
    *,
    replay: ReplaySettings | None = ReplaySettings(slots=9),  # noqa: B008
    digest: str | None = DIGEST,
    failing: bool = False,
    outputs: tuple[WorkflowValueBinding, ...] = (),
    attempts: int = 1,
) -> WorkflowCandidate:
    """Return a workflow whose one step asks a model, and may then fail."""

    steps = [
        WorkflowCandidateStep(
            id=STEP_ID,
            strategy=strategy,
            replay=replay,
            definition_digest=digest,
            outputs=outputs,
            retry_policy=WorkflowRetryPolicy(max_attempts=attempts),
        )
    ]

    if failing:
        steps.append(
            WorkflowCandidateStep(id=FAILING_STEP_ID, strategy=Failing(), depends_on=(STEP_ID,))
        )

    return WorkflowCandidate(
        metadata=WorkflowMetadata(id=WORKFLOW_ID, name="asks", description="A workflow."),
        steps=tuple(steps),
    )


class Replays:
    """One index and one evidence store, and runners that replay from them."""

    def __init__(self) -> None:
        self.answers = InMemoryReplayAnswerRepository()
        self.runs = InMemoryWorkflowRunRepository()
        self.drawn: list[int] = []

    def replay(
        self,
        source: ReplaySource = ReplaySource.CONFIGURED,
        draw: Callable[[int], int] = ALWAYS,
        mode: ReplayMode = ReplayMode.SLOTS,
    ) -> RunReplay:
        """Return a replay drawing as given, remembering what it was asked to draw from."""

        def drawing(slots: int) -> int:
            self.drawn.append(slots)

            return draw(slots)

        return RunReplay(
            answers=self.answers, runs=self.runs, source=source, draw=drawing, mode=mode
        )

    def run(
        self,
        workflow: WorkflowCandidate,
        *,
        source: ReplaySource = ReplaySource.CONFIGURED,
        draw: Callable[[int], int] = ALWAYS,
        context: Context | None = None,
        mode: ReplayMode = ReplayMode.SLOTS,
    ) -> WorkflowRun:
        """Run a workflow as its caller would, keeping its run."""

        run = asyncio.run(
            WorkflowRunner(replay=self.replay(source, draw, mode)).run_recording_failures(
                workflow, context if context is not None else Context()
            )
        )
        self.runs.save(run)

        return run

    def found(
        self,
        key: str = KEY,
        *,
        sensitivity: Sensitivity = Sensitivity.RESTRICTED,
    ) -> list[UUID]:
        """Return the runs whose answers are found under a key, the latest first."""

        return [
            answer.run_id
            for answer in self.answers.answers(
                key, sources=frozenset(ReplaySource), sensitivity=sensitivity, most=999
            )
        ]


def metrics_of(run: WorkflowRun) -> StrategyExecutionMetrics:
    """Return the metrics of the run's asking step."""

    execution = run.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics


def labelled(sensitivity: Sensitivity) -> Context:
    """Return the initial context of a run whose input was given a label."""

    event: ContextEvent = create_input_sensitivity_event(sensitivity, producer="test")

    return Context(events=(event,))


# Recording


def test_a_run_that_succeeds_records_its_answers_as_its_runners() -> None:
    replays = Replays()
    asking = Asking()
    run = replays.run(candidate(asking), source=ReplaySource.PRODUCTION)
    (recorded,) = replays.answers.answers(
        KEY,
        sources=frozenset({ReplaySource.PRODUCTION}),
        sensitivity=Sensitivity.INTERNAL,
        most=9,
    )

    assert asking.calls == 1
    assert (recorded.run_id, recorded.step_id, recorded.step_digest) == (run.id, STEP_ID, DIGEST)


def test_a_step_that_does_not_replay_still_records_its_answer() -> None:
    replays = Replays()
    run = replays.run(candidate(Asking(), replay=None))

    assert replays.found() == [run.id]
    assert replays.drawn == []


def test_a_run_that_fails_records_nothing() -> None:
    replays = Replays()
    run = replays.run(candidate(Asking(), failing=True))

    assert run.failed
    assert replays.found() == []


def test_a_step_whose_definition_is_unknown_records_nothing() -> None:
    replays = Replays()
    replays.run(candidate(Asking(), digest=None))

    assert replays.found() == []


def test_a_runner_without_replay_records_nothing_and_replays_nothing() -> None:
    replays = Replays()
    replays.run(candidate(Asking()))
    asking = Asking("no")
    run = asyncio.run(WorkflowRunner().run(candidate(asking), Context()))

    assert asking.calls == 1
    assert run.steps[0].execution is not None
    assert run.steps[0].execution.output == "no"
    assert len(replays.found()) == 1


class Unrecording(InMemoryReplayAnswerRepository):
    """An index that cannot record."""

    def record(self, answers: Sequence[RecordedAnswer]) -> int:
        """Fail."""

        raise RuntimeError("The disk is full.")


def test_a_run_whose_answers_cannot_be_recorded_returns_as_it_ran() -> None:
    replay = RunReplay(
        answers=Unrecording(),
        runs=InMemoryWorkflowRunRepository(),
        source=ReplaySource.CONFIGURED,
    )
    run = asyncio.run(WorkflowRunner(replay=replay).run(candidate(Asking()), Context()))

    assert run.succeeded


# Replaying


def test_a_step_is_given_a_recorded_answer_instead_of_asking() -> None:
    replays = Replays()
    first = replays.run(candidate(Asking("yes")))
    asking = Asking("no")
    second = replays.run(candidate(asking))
    metrics = metrics_of(second)

    assert asking.calls == 0
    assert second.succeeded
    assert second.steps[0].execution is not None
    assert second.steps[0].execution.output == "yes"
    assert metrics.replayed_from == ReplayOrigin(run_id=first.id, step_id=STEP_ID)
    assert metrics.replay_key == KEY
    assert (metrics.provider, metrics.model) == ("openrouter", "acme/small")
    assert metrics.estimated_cost_usd == 0.0
    assert metrics.cost_basis is None
    assert (metrics.prompt_tokens, metrics.total_tokens, metrics.latency_ms) == (None, None, None)


def test_a_replayed_answer_is_not_recorded_again() -> None:
    replays = Replays()
    first = replays.run(candidate(Asking()))
    replays.run(candidate(Asking()))

    assert replays.found() == [first.id]


def test_a_step_replays_with_probability_n_over_slots_plus_one() -> None:
    replays = Replays()
    replays.run(candidate(Asking()), draw=NEVER)
    asking = Asking()
    replays.run(candidate(asking, replay=ReplaySettings(slots=4)), draw=NEVER)

    assert replays.drawn == [5]
    assert asking.calls == 1
    assert len(replays.found()) == 2


def test_the_draw_chooses_among_the_latest_answers_no_more_than_the_slots() -> None:
    replays = Replays()
    runs = [replays.run(candidate(Asking(str(n))), draw=NEVER) for n in range(3)]
    settings = ReplaySettings(slots=2)
    second = replays.run(candidate(Asking(), replay=settings), draw=lambda _: 1)

    assert replays.drawn[-1] == 3
    assert metrics_of(second).replayed_from == ReplayOrigin(run_id=runs[1].id, step_id=STEP_ID)


class Refusing:
    """A draw that must not be made."""

    def __call__(self, _slots: int) -> int:
        raise AssertionError("Nothing was to be drawn.")


@pytest.mark.parametrize(
    ("replay", "asking"),
    [
        (ReplaySettings(slots=0), Asking()),
        (None, Asking()),
        (ReplaySettings(slots=9), Asking(key=None)),
    ],
    ids=["no slots", "no replay", "no model bound"],
)
def test_a_step_that_cannot_replay_asks_and_draws_nothing(
    replay: ReplaySettings | None,
    asking: Asking,
) -> None:
    replays = Replays()
    replays.run(candidate(Asking()))
    replays.run(candidate(asking, replay=replay), draw=Refusing())

    assert asking.calls == 1


def test_a_step_with_no_answers_found_asks_and_draws_nothing() -> None:
    replays = Replays()
    replays.run(candidate(Asking(key=OTHER_KEY)))
    asking = Asking()
    replays.run(candidate(asking), draw=Refusing())

    assert asking.calls == 1


class Unrenderable(Asking):
    """A step whose input cannot be rendered."""

    def replay_key(self, _context: Context) -> str | None:
        """Fail to render."""

        raise KeyError("message")


def test_a_step_whose_key_cannot_be_rendered_asks() -> None:
    replays = Replays()
    replays.run(candidate(Asking()))
    asking = Unrenderable("no")
    run = replays.run(candidate(asking), draw=Refusing())

    assert asking.calls == 1
    assert metrics_of(run).replayed_from is None


def test_a_retry_after_a_replayed_answer_asks() -> None:
    replays = Replays()
    replays.run(candidate(Asking("plain")))
    asking = Asking({"n": 1})
    run = replays.run(
        candidate(asking, outputs=(WorkflowValueBinding(name="n", path=("n",)),), attempts=2)
    )
    first, second = run.steps[0].attempts

    assert run.succeeded
    assert first.failure is not None
    assert second.execution is not None
    assert second.execution.output == {"n": 1}
    assert asking.calls == 1


# Whose answers


def test_a_production_run_is_given_only_productions_answers() -> None:
    replays = Replays()
    replays.run(candidate(Asking("configured")), source=ReplaySource.CONFIGURED)
    asking = Asking("production")
    replays.run(candidate(asking), source=ReplaySource.PRODUCTION)
    again = replays.run(candidate(Asking()), source=ReplaySource.PRODUCTION)

    assert asking.calls == 1
    assert again.steps[0].execution is not None
    assert again.steps[0].execution.output == "production"


def test_a_configured_run_is_given_productions_answers_too() -> None:
    replays = Replays()
    replays.run(candidate(Asking("production")), source=ReplaySource.PRODUCTION)
    asking = Asking()
    run = replays.run(candidate(asking), source=ReplaySource.CONFIGURED)

    assert asking.calls == 0
    assert run.steps[0].execution is not None
    assert run.steps[0].execution.output == "production"


def test_runs_read_the_sources_their_kind_allows() -> None:
    replays = Replays()

    assert replays.replay(ReplaySource.PRODUCTION).sources == {ReplaySource.PRODUCTION}
    assert replays.replay(ReplaySource.CONFIGURED).sources == set(ReplaySource)
    assert RunReplay.production(answers=replays.answers, runs=replays.runs).source is (
        ReplaySource.PRODUCTION
    )
    assert RunReplay.configured(answers=replays.answers, runs=replays.runs).source is (
        ReplaySource.CONFIGURED
    )


def test_a_run_is_never_given_an_answer_more_sensitive_than_it_is() -> None:
    replays = Replays()
    replays.run(candidate(Asking("secret")), context=labelled(Sensitivity.RESTRICTED))
    asking = Asking("plain")
    replays.run(candidate(asking))
    restricted = replays.run(candidate(Asking()), context=labelled(Sensitivity.RESTRICTED))

    assert asking.calls == 1
    assert restricted.steps[0].execution is not None
    assert restricted.steps[0].execution.output == "plain"


def test_scope_step_is_given_only_answers_its_own_definition_recorded() -> None:
    replays = Replays()
    replays.run(candidate(Asking("elsewhere"), digest=OTHER_DIGEST))
    step = ReplaySettings(slots=9, scope=ReplayScope.STEP)
    asking = Asking("here")
    replays.run(candidate(asking, replay=step))
    again = replays.run(candidate(Asking(), replay=step))
    shared = replays.run(candidate(Asking(), digest=OTHER_DIGEST))

    assert asking.calls == 1
    assert again.steps[0].execution is not None
    assert again.steps[0].execution.output == "here"
    assert shared.steps[0].execution is not None
    assert shared.steps[0].execution.output == "here"


# Answers no longer given


def test_an_evicted_runs_answer_is_not_given() -> None:
    replays = Replays()
    first = replays.run(candidate(Asking()))
    replays.answers.evict_run(first.id)
    asking = Asking()
    replays.run(candidate(asking))

    assert asking.calls == 1


def test_an_answer_whose_evidence_is_gone_is_not_given() -> None:
    replays = Replays()
    replays.answers.record(
        (
            RecordedAnswer(
                key=KEY,
                step_digest=DIGEST,
                run_id=UUID(int=7),
                step_id=STEP_ID,
                recorded_at=datetime(2026, 12, 2, tzinfo=UTC),
                source=ReplaySource.CONFIGURED,
                sensitivity=Sensitivity.INTERNAL,
            ),
        )
    )
    asking = Asking()
    replays.run(candidate(asking))

    assert asking.calls == 1


def test_an_answer_whose_step_no_longer_holds_its_key_is_not_given() -> None:
    replays = Replays()
    first = replays.run(candidate(Asking(key=OTHER_KEY)))
    replays.answers.record(
        (
            RecordedAnswer(
                key=KEY,
                step_digest=DIGEST,
                run_id=first.id,
                step_id=STEP_ID,
                recorded_at=first.completed_at,
                source=ReplaySource.CONFIGURED,
                sensitivity=Sensitivity.INTERNAL,
            ),
        )
    )
    asking = Asking()
    replays.run(candidate(asking))

    assert asking.calls == 1


def test_a_run_judged_bad_is_never_replayed_again(tmp_path: Path) -> None:
    repositories = open_repositories(tmp_path / "azathoth.db")
    replay = RunReplay.configured(answers=repositories.replay_answers, runs=repositories.runs)
    judged = asyncio.run(WorkflowRunner(replay=replay).run(candidate(Asking()), Context()))
    good = asyncio.run(
        WorkflowRunner(replay=replay).run(candidate(Asking(key=OTHER_KEY)), Context())
    )
    repositories.runs.save(judged)
    repositories.runs.save(good)

    record_feedback(repositories, good.id, "good", reason=None, corrected_output=None)
    record_feedback(repositories, judged.id, "bad", reason="It lied.", corrected_output=None)
    record_feedback(repositories, judged.id, "good", reason=None, corrected_output=None)

    sources = frozenset(ReplaySource)

    assert (
        repositories.replay_answers.answers(
            KEY, sources=sources, sensitivity=Sensitivity.INTERNAL, most=9
        )
        == ()
    )
    assert (
        len(
            repositories.replay_answers.answers(
                OTHER_KEY, sources=sources, sensitivity=Sensitivity.INTERNAL, most=9
            )
        )
        == 1
    )


# How a run is told to replay


def test_a_run_told_latest_is_given_the_latest_answer_whatever_its_slots() -> None:
    replays = Replays()
    replays.run(candidate(Asking("first")), draw=NEVER)
    second = replays.run(candidate(Asking("second")), draw=NEVER)

    for replay in (None, ReplaySettings(slots=0), ReplaySettings(slots=9)):
        asking = Asking()
        run = replays.run(candidate(asking, replay=replay), draw=Refusing(), mode=ReplayMode.LATEST)

        assert asking.calls == 0
        assert metrics_of(run).replayed_from == ReplayOrigin(run_id=second.id, step_id=STEP_ID)


def test_a_run_told_latest_with_nothing_found_asks() -> None:
    replays = Replays()
    asking = Asking()
    replays.run(candidate(asking), mode=ReplayMode.LATEST)

    assert asking.calls == 1
    assert len(replays.found()) == 1


def test_a_run_told_latest_keeps_to_its_steps_scope() -> None:
    replays = Replays()
    replays.run(candidate(Asking(), digest=OTHER_DIGEST))
    step = ReplaySettings(slots=9, scope=ReplayScope.STEP)
    asking = Asking()
    replays.run(candidate(asking, replay=step), mode=ReplayMode.LATEST)

    assert asking.calls == 1


def test_a_run_told_latest_is_still_given_only_what_its_label_allows() -> None:
    replays = Replays()
    replays.run(candidate(Asking()), context=labelled(Sensitivity.RESTRICTED))
    asking = Asking()
    replays.run(candidate(asking), mode=ReplayMode.LATEST)

    assert asking.calls == 1


def test_a_run_told_off_asks_every_model_and_records_its_answers() -> None:
    replays = Replays()
    replays.run(candidate(Asking()))
    asking = Asking()
    run = replays.run(candidate(asking), draw=Refusing(), mode=ReplayMode.OFF)

    assert asking.calls == 1
    assert replays.found()[0] == run.id


def test_production_is_never_told_to_give_the_latest_answer() -> None:
    replays = Replays()

    with pytest.raises(ValueError, match=LATEST_IN_PRODUCTION_MESSAGE):
        replays.replay(ReplaySource.PRODUCTION, mode=ReplayMode.LATEST)

    production = replays.replay(ReplaySource.PRODUCTION)

    with pytest.raises(ValueError, match=LATEST_IN_PRODUCTION_MESSAGE):
        production.with_mode(ReplayMode.LATEST)

    assert production.with_mode(ReplayMode.OFF).mode is ReplayMode.OFF
    assert replays.replay().with_mode(ReplayMode.LATEST).mode is ReplayMode.LATEST


# What the runner is given


def test_a_tracing_runner_replays_from_the_replay_it_is_given() -> None:
    replays = Replays()
    replay = replays.replay()

    assert tracing_runner(NO_TELEMETRY, replay=replay).replay is replay
    assert tracing_runner(NO_TELEMETRY).replay is None


def test_a_generated_step_carries_how_it_replays_and_its_definition() -> None:
    declared = WorkflowStepSpecification(
        id=STEP_ID,
        specification=create_specification().model_copy(
            update={
                "model_selection": FixedModelSelection(provider="provider-a", model="thinker"),
            }
        ),
        replay=ReplaySettings(slots=3, scope=ReplayScope.STEP),
    )
    specification = WorkflowSpecification(
        metadata=WorkflowMetadata(id=WORKFLOW_ID, name="asks", description="A workflow."),
        steps=(declared,),
    )
    workflow = generate_workflow_candidate(
        specification,
        ModelCatalog(models=(THINKER,)),
        LanguageModelRegistry(models={BINDING: thinker()}),
    )
    (step,) = workflow.steps

    assert step.replay == ReplaySettings(slots=3, scope=ReplayScope.STEP)
    assert step.definition_digest == declared.definition_digest
    assert candidate_digests(workflow) == {STEP_ID: declared.definition_digest}
    assert isinstance(step.strategy, ReplayableStrategy)


# Strategies name their key before asking


BINDING = "provider-a/thinker"

THINKER = ModelMetadata(provider="provider-a", model="thinker", display_name="Thinker")


def thinker() -> DeterministicLanguageModel:
    """Return the model the strategies here are bound to."""

    return DeterministicLanguageModel(provider="provider-a", model="thinker")


def context_strategy(*, citations: CitationPolicy | None = None) -> ContextPromptStrategy:
    """Return a context prompt strategy bound to the thinker."""

    return ContextPromptStrategy(
        metadata=spend.metadata(STEP_ID),
        template=PromptTemplate(
            text="Classify: {message}",
            bindings=(
                PromptBinding(
                    variable_name="message",
                    event_type="customer.message.received",
                    field_name="message",
                ),
            ),
        ),
        language_model=thinker(),
        model_binding=ModelBinding(identifier=BINDING),
        citations=citations,
    )


MESSAGE = Context(
    events=(
        ContextEvent(
            event_type="customer.message.received",
            payload={"message": "Where is my order?"},
            producer="test",
        ),
    )
)


def test_a_context_prompt_names_the_key_its_answer_is_kept_under() -> None:
    strategy = context_strategy()
    outcome = asyncio.run(strategy.run(MESSAGE))

    assert isinstance(strategy, ReplayableStrategy)
    assert outcome.metrics is not None
    assert strategy.replay_key(MESSAGE) == outcome.metrics.replay_key
    assert strategy.replay_key(MESSAGE) == prompt_replay_key(
        model=BINDING,
        prompt=Prompt(text="Classify: Where is my order?"),
        output_format=PromptOutputFormat.TEXT,
    )


def test_a_prompt_asking_for_native_citations_names_that_it_does() -> None:
    native = context_strategy(citations=CitationPolicy(native=True)).replay_key(MESSAGE)

    assert native == prompt_replay_key(
        model=BINDING,
        prompt=Prompt(text="Classify: Where is my order?", native_citations=True),
        output_format=PromptOutputFormat.TEXT,
    )
    assert native != context_strategy().replay_key(MESSAGE)


def test_a_strategy_with_no_model_bound_names_no_key() -> None:
    strategy = ContextPromptStrategy(
        metadata=spend.metadata(STEP_ID),
        template=PromptTemplate(text="Hello."),
        language_model=thinker(),
    )

    assert strategy.replay_key(Context()) is None
    assert decisions.strategy(binding=None).replay_key(decisions.CONTEXT) is None


def test_a_decision_names_the_key_its_answers_are_kept_under() -> None:
    strategy = decisions.strategy()
    outcome = asyncio.run(strategy.run(decisions.CONTEXT))

    assert isinstance(strategy, ReplayableStrategy)
    assert outcome.metrics is not None
    assert outcome.metrics.replay_key is not None
    assert strategy.replay_key(decisions.CONTEXT) == outcome.metrics.replay_key


# Metrics


def test_metrics_not_replayed_serialize_as_they_always_did() -> None:
    assert "replayed_from" not in StrategyExecutionMetrics().model_dump()

    origin = ReplayOrigin(run_id=UUID(int=1), step_id=UUID(int=2))
    dumped = StrategyExecutionMetrics(replayed_from=origin).model_dump(mode="json")

    assert dumped["replayed_from"] == {"run_id": str(UUID(int=1)), "step_id": str(UUID(int=2))}
