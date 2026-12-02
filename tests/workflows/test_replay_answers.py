"""Tests that a model's answers are recorded by their replay key, and found again (ADR 0153).

A step bound to a model names its answer's key in its metrics. A run's
recorded answers say where each answer is, its run and step, under that
key, with its step's definition, whose runs recorded it and how sensitive
they were. They are kept once each, found latest first, by key, source,
label and step, and a run's answers can be evicted.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.context import Context
from azathoth.persistence.repositories import open_repositories
from azathoth.prompting import (
    FixedModelSelection,
    PromptOutputFormat,
    PromptStrategy,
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
from azathoth.strategies import StrategyExecutionMetrics, StrategyOutcome
from azathoth.workflows import (
    InMemoryReplayAnswerRepository,
    RecordedAnswer,
    ReplayAnswerRepository,
    ReplaySource,
    SQLiteReplayAnswerRepository,
    WorkflowMetadata,
    WorkflowSpecification,
    WorkflowStepSpecification,
    recorded_answers,
    specification_digests,
)
from tests.model_authorization import generate_prompt_candidates
from tests.prompting.test_candidates import create_specification
from tests.workflows import test_spend_ledger as spend

KEY = "a" * 64

OTHER_KEY = "b" * 64

STEP_DIGEST = "c" * 64

OTHER_STEP_DIGEST = "d" * 64

AT = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)

THINKER = ModelMetadata(provider="provider-a", model="thinker", display_name="Thinker")


def answer(
    run: int,
    *,
    key: str = KEY,
    source: ReplaySource = ReplaySource.CONFIGURED,
    sensitivity: Sensitivity = Sensitivity.INTERNAL,
    step_digest: str = STEP_DIGEST,
    step: int = 1,
) -> RecordedAnswer:
    return RecordedAnswer(
        key=key,
        step_digest=step_digest,
        run_id=UUID(int=run),
        step_id=UUID(int=1000 + step),
        recorded_at=AT + timedelta(minutes=run),
        source=source,
        sensitivity=sensitivity,
    )


# A step names its answer's key


def fixed_candidate(text: str) -> PromptStrategy:
    specification = create_specification().model_copy(
        update={
            "prompt": Prompt(text=text),
            "model_selection": FixedModelSelection(provider="provider-a", model="thinker"),
        }
    )
    (candidate,) = generate_prompt_candidates(
        specification,
        ModelCatalog(models=(THINKER,)),
        LanguageModelRegistry(
            models={
                "provider-a/thinker": DeterministicLanguageModel(
                    provider="provider-a", model="thinker"
                )
            }
        ),
    )

    return candidate


def key_of(text: str) -> str | None:
    """Return the replay key a bound step asking `text` names in its metrics."""

    outcome = asyncio.run(fixed_candidate(text).run(Context()))

    assert outcome.metrics is not None

    return outcome.metrics.replay_key


def test_a_step_bound_to_a_model_names_the_key_of_its_answer() -> None:
    key = key_of("Is Earth round?")

    assert key == prompt_replay_key(
        model="provider-a/thinker",
        prompt=Prompt(text="Is Earth round?"),
        output_format=PromptOutputFormat.TEXT,
    )
    assert key_of("Is Earth round?") == key
    assert key_of("Is Mars round?") != key


def test_metrics_without_a_replay_key_serialize_as_they_always_did() -> None:
    assert "replay_key" not in StrategyExecutionMetrics(provider="p", model="m").model_dump()
    assert StrategyExecutionMetrics(replay_key=KEY).model_dump()["replay_key"] == KEY

    with pytest.raises(ValueError):
        StrategyExecutionMetrics(replay_key="not a digest")


# A run's recorded answers


class Answering(spend.Calling):
    """A step whose model's answer names a replay key."""

    def __init__(self, key: str | None) -> None:
        super().__init__(0.0)
        self._key = key

    async def run(self, context: Context) -> StrategyOutcome:
        outcome = await super().run(context)

        assert outcome.metrics is not None

        return outcome.model_copy(
            update={"metrics": outcome.metrics.model_copy(update={"replay_key": self._key})}
        )


def specification() -> WorkflowSpecification:
    """Return the specification of `spend.one_run`'s one step."""

    return WorkflowSpecification(
        metadata=WorkflowMetadata(id=spend.PARENT_ID, name="solo", description="A workflow."),
        steps=(
            WorkflowStepSpecification(
                id=spend.CHILD_STEP,
                specification=create_specification(),
            ),
        ),
    )


def test_a_runs_answers_are_recorded_by_key_where_they_are() -> None:
    run = spend.one_run(Answering(KEY))
    workflow = specification()
    (recorded,) = recorded_answers(run, specification_digests(workflow), ReplaySource.PRODUCTION)
    (step,) = workflow.steps

    assert recorded.key == KEY
    assert recorded.step_digest == step.definition_digest
    assert (recorded.run_id, recorded.step_id) == (run.id, spend.CHILD_STEP)
    assert recorded.source is ReplaySource.PRODUCTION
    assert recorded.sensitivity is Sensitivity.INTERNAL
    execution = run.steps[0].execution

    assert execution is not None
    assert recorded.recorded_at == execution.completed_at


def test_a_step_whose_answer_names_no_key_is_not_recorded() -> None:
    assert (
        recorded_answers(
            spend.one_run(Answering(None)),
            specification_digests(specification()),
            ReplaySource.CONFIGURED,
        )
        == ()
    )


def test_a_step_the_specification_does_not_name_is_not_recorded() -> None:
    other = specification().model_copy(update={"steps": ()}, deep=False)

    assert (
        recorded_answers(
            spend.one_run(Answering(KEY)), specification_digests(other), ReplaySource.CONFIGURED
        )
        == ()
    )


def test_a_recorded_answer_names_digests_and_nothing_else() -> None:
    assert answer(1).model_dump(mode="json")["key"] == KEY

    with pytest.raises(ValueError):
        RecordedAnswer.model_validate({**answer(1).model_dump(), "key": "short"})

    with pytest.raises(ValueError):
        RecordedAnswer.model_validate({**answer(1).model_dump(), "output": "yes"})


# Keeping and finding them


@pytest.fixture(params=["memory", "sqlite", "repositories"])
def repository(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> ReplayAnswerRepository:
    makers: dict[str, Callable[[], ReplayAnswerRepository]] = {
        "memory": InMemoryReplayAnswerRepository,
        "sqlite": lambda: SQLiteReplayAnswerRepository(tmp_path / "answers.db"),
        "repositories": lambda: open_repositories(tmp_path / "azathoth.db").replay_answers,
    }

    return makers[str(request.param)]()


def found(repository: ReplayAnswerRepository, **kwargs: object) -> list[int]:
    arguments: dict[str, object] = {
        "sources": frozenset(ReplaySource),
        "sensitivity": Sensitivity.RESTRICTED,
        "most": 10,
        **kwargs,
    }
    key = str(arguments.pop("key", KEY))

    return [
        answer.run_id.int
        for answer in repository.answers(key, **arguments)  # type: ignore[arg-type]
    ]


def test_answers_are_kept_once_each_by_run_and_step(
    repository: ReplayAnswerRepository,
) -> None:
    assert repository.record((answer(1), answer(2))) == 2
    assert repository.record((answer(2), answer(3), answer(1, step=2))) == 2
    assert repository.record(()) == 0
    assert sorted(found(repository)) == [1, 1, 2, 3]


def test_answers_are_found_by_key_latest_first_and_no_more_than_asked(
    repository: ReplayAnswerRepository,
) -> None:
    repository.record(tuple(answer(run) for run in range(1, 6)))
    repository.record((answer(6, key=OTHER_KEY),))

    assert found(repository) == [5, 4, 3, 2, 1]
    assert found(repository, most=2) == [5, 4]
    assert found(repository, most=0) == []
    assert found(repository, key=OTHER_KEY) == [6]
    assert found(repository, key="e" * 64) == []


def test_answers_are_found_from_the_sources_asked_for(
    repository: ReplayAnswerRepository,
) -> None:
    repository.record((answer(1, source=ReplaySource.PRODUCTION), answer(2)))

    assert found(repository, sources=frozenset({ReplaySource.PRODUCTION})) == [1]
    assert found(repository, sources=frozenset({ReplaySource.CONFIGURED})) == [2]
    assert found(repository, sources=frozenset()) == []


def test_answers_are_found_only_for_a_run_as_sensitive_as_theirs(
    repository: ReplayAnswerRepository,
) -> None:
    repository.record(
        (
            answer(1, sensitivity=Sensitivity.PUBLIC),
            answer(2, sensitivity=Sensitivity.INTERNAL),
            answer(3, sensitivity=Sensitivity.RESTRICTED),
        )
    )

    assert found(repository, sensitivity=Sensitivity.PUBLIC) == [1]
    assert found(repository, sensitivity=Sensitivity.INTERNAL) == [2, 1]
    assert found(repository, sensitivity=Sensitivity.RESTRICTED) == [3, 2, 1]


def test_answers_are_found_by_their_steps_definition_when_asked(
    repository: ReplayAnswerRepository,
) -> None:
    repository.record((answer(1), answer(2, step_digest=OTHER_STEP_DIGEST)))

    assert found(repository, step_digest=STEP_DIGEST) == [1]
    assert found(repository, step_digest=OTHER_STEP_DIGEST) == [2]
    assert found(repository) == [2, 1]


def test_an_evicted_runs_answers_are_never_found_kept_or_to_come(
    repository: ReplayAnswerRepository,
) -> None:
    repository.record((answer(1), answer(1, step=2), answer(2)))

    assert repository.evict_run(UUID(int=1)) == 2
    assert repository.evict_run(UUID(int=1)) == 0
    assert repository.evict_run(UUID(int=99)) == 0
    assert found(repository) == [2]
    assert repository.record((answer(1, step=3),)) == 1
    assert found(repository) == [2]


def test_what_is_kept_is_returned_as_it_was_recorded(
    repository: ReplayAnswerRepository,
) -> None:
    kept = answer(7, source=ReplaySource.PRODUCTION, sensitivity=Sensitivity.PUBLIC)

    repository.record((kept,))

    assert repository.answers(
        KEY, sources=frozenset(ReplaySource), sensitivity=Sensitivity.PUBLIC, most=1
    ) == (kept,)
