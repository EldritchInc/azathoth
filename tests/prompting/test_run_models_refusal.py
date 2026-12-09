"""Tests that a step sends nothing to a model its run may not use (ADR 0168).

A run started with models to use, as the wiki's judge and weigher are,
sends a prompt only to a language model it names, and a decision step's
input only to a decision model it names. Nothing is sent otherwise, and
the step says which models its run may use.
"""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID

import pytest

from azathoth.context import (
    Context,
    LineageRun,
    LineageStep,
    RunModels,
    StepLineage,
    running_step,
)
from azathoth.prompting import ModelBinding, ModelNotAllowedError, PromptStrategy
from azathoth.providers import DeterministicLanguageModel, ModelResponse, Prompt
from azathoth.strategies import StrategyMetadata
from tests.prompting.test_context_candidates import FIRST_IDENTIFIER, SECOND_IDENTIFIER
from tests.prompting.test_decision_steps import JEV, RecordingDecisionModel
from tests.prompting.test_decision_steps import strategy as decision_strategy
from tests.prompting.test_restricted_input import CONTEXT, RecordingModel
from tests.prompting.test_restricted_input import strategy as context_strategy

STEP_ID = UUID("c1680000-0000-4000-8000-000000000301")


def allowing(
    models: RunModels | None,
) -> StepLineage:
    """Return the lineage of a step of a run that may use only `models`, or any."""

    return StepLineage(
        step=LineageStep(workflow_id=UUID(int=10), run_id=UUID(int=11), step_id=STEP_ID, attempt=1),
        depth=0,
        root=LineageRun(workflow_id=UUID(int=10), run_id=UUID(int=11)),
        models=models,
    )


def in_step(
    lineage: StepLineage,
    run: Callable[[], Awaitable[object]],
) -> object:
    async def running() -> object:
        with running_step(lineage):
            return await run()

    return asyncio.run(running())


class RecordingFixed:
    """A fixed prompt's language model that records each prompt it is sent."""

    def __init__(self) -> None:
        self.prompts: list[Prompt] = []
        self._model = DeterministicLanguageModel(
            provider="provider-a", model="classifier", response_text="fixed"
        )

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        self.prompts.append(prompt)

        return await self._model.complete(prompt)


def fixed(
    model: RecordingFixed,
    identifier: str = FIRST_IDENTIFIER,
) -> PromptStrategy:
    return PromptStrategy(
        metadata=StrategyMetadata(
            id=UUID(int=2), name="Greet", description="Say hello.", version="1.0.0"
        ),
        prompt=Prompt(text="Say hello."),
        language_model=model,
        model_binding=ModelBinding(identifier=identifier),
    )


# A context prompt


def test_a_prompt_is_sent_only_to_a_language_model_its_run_may_use() -> None:
    model = RecordingModel()
    target = context_strategy(model, None)

    with pytest.raises(ModelNotAllowedError) as refused:
        in_step(
            allowing(RunModels(language=(SECOND_IDENTIFIER,), decision=(JEV,))),
            lambda: target.run(CONTEXT),
        )

    assert str(refused.value) == (
        f"Step {STEP_ID} sent nothing. {FIRST_IDENTIFIER} is not a model this run may use; "
        f"it may use {SECOND_IDENTIFIER}."
    )
    assert model.prompts == []

    answered = in_step(
        allowing(RunModels(language=(FIRST_IDENTIFIER,), decision=(JEV,))),
        lambda: target.run(CONTEXT),
    )

    assert answered is not None
    assert len(model.prompts) == 1


def test_a_run_that_names_no_models_may_use_any() -> None:
    model = RecordingModel()
    target = context_strategy(model, None)

    in_step(allowing(None), lambda: target.run(CONTEXT))

    assert len(model.prompts) == 1


# A fixed prompt


def test_a_fixed_prompt_is_sent_only_to_a_language_model_its_run_may_use() -> None:
    model = RecordingFixed()
    target = fixed(model)

    with pytest.raises(ModelNotAllowedError, match=f"Step {STEP_ID} sent nothing"):
        in_step(allowing(RunModels(language=(SECOND_IDENTIFIER,))), lambda: target.run(Context()))

    assert model.prompts == []

    in_step(allowing(RunModels(language=(FIRST_IDENTIFIER,))), lambda: target.run(Context()))

    assert len(model.prompts) == 1


def test_an_effort_of_a_named_model_is_that_model() -> None:
    model = RecordingFixed()
    target = fixed(model, f"{FIRST_IDENTIFIER}@high")

    in_step(allowing(RunModels(language=(FIRST_IDENTIFIER,))), lambda: target.run(Context()))

    assert len(model.prompts) == 1


# A decision


def test_a_decision_is_asked_only_of_a_decision_model_its_run_may_use() -> None:
    model = RecordingDecisionModel()
    target = decision_strategy(model)

    with pytest.raises(ModelNotAllowedError) as refused:
        in_step(allowing(RunModels(language=(JEV,))), lambda: target.run(CONTEXT))

    assert str(refused.value) == (
        f"Step {STEP_ID} sent nothing. {JEV} is not a decision model this run may use; "
        "it may use none."
    )
    assert model.requests == []

    in_step(allowing(RunModels(decision=(JEV,))), lambda: target.run(CONTEXT))

    assert len(model.requests) == 1
