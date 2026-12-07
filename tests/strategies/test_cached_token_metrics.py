"""Tests that every call records each kind of token a price reads.

A price may rate a prompt token the provider read from its own prompt cache,
and one it wrote there, apart from the rest (ADR 0146). A step's metrics and
a judge call's usage record how many of each the reply named, so a call can
be priced again later from what it recorded. A count the reply did not name
is left out, and metrics or usage recorded before 1.8, which name none,
serialize and read as they always did. A decision step records the effort
its model was asked for, as a prompt step does.
"""

import asyncio
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.api import StepMetrics
from azathoth.context import Context
from azathoth.evaluation import EvaluationEvidence, EvaluationResult, EvaluationStatus
from azathoth.evaluation.judges import JudgeEntry
from azathoth.evaluation.semantic import _judge_call, judge_call_usages
from azathoth.prompting import (
    ContextDecisionStrategy,
    ContextPromptStrategy,
    ModelBinding,
    PromptTemplate,
)
from azathoth.providers import ModelResponse, PredicateQuestion, Prompt
from azathoth.strategies import StrategyExecutionMetrics, StrategyMetadata
from azathoth.workflows import WorkflowRunner
from tests.examples.test_decision_triage_example import JEV, TriageModel
from tests.workflows.test_spend_ledger import call, workflow


class Cached:
    """A model whose reply names the prompt tokens its provider read from and wrote to cache."""

    def __init__(
        self,
        cached: int,
        written: int,
    ) -> None:
        self._cached = cached
        self._written = written

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Reply."""

        del prompt

        return ModelResponse(
            text="Done.",
            provider="anthropic",
            model="claude-opus-5-5",
            prompt_tokens=10_000,
            completion_tokens=500,
            total_tokens=10_500,
            latency_ms=40,
            estimated_cost_usd=0.03,
            cost_basis="estimated",
            cached_prompt_tokens=self._cached,
            cache_write_prompt_tokens=self._written,
        )


def recorded(
    cached: int,
    written: int,
) -> StrategyExecutionMetrics:
    """Run one prompt step and return what its call recorded."""

    strategy = ContextPromptStrategy(
        metadata=StrategyMetadata(
            id=UUID("c1620000-0000-4000-8000-000000000301"),
            name="ask",
            description="Ask.",
            version="1.0.0",
        ),
        template=PromptTemplate(text="Answer."),
        language_model=Cached(cached, written),
    )
    run = asyncio.run(
        WorkflowRunner().run_recording_failures(
            workflow(UUID(int=1), UUID(int=2), strategy, "asked"), Context()
        )
    )
    execution = run.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics


# Steps


def test_a_step_records_the_prompt_tokens_read_from_and_written_to_cache() -> None:
    metrics = recorded(8_000, 1_000)

    assert (metrics.cached_prompt_tokens, metrics.cache_write_prompt_tokens) == (8_000, 1_000)
    assert metrics.prompt_tokens == 10_000


def test_a_reply_that_named_no_cached_tokens_records_none() -> None:
    metrics = recorded(0, 0)

    assert (metrics.cached_prompt_tokens, metrics.cache_write_prompt_tokens) == (None, None)
    assert "cached_prompt_tokens" not in metrics.model_dump()
    assert "cache_write_prompt_tokens" not in metrics.model_dump()


def test_metrics_recorded_before_1_8_read_and_serialize_as_they_always_did() -> None:
    stored = {
        "provider": "xai",
        "model": "grok-5",
        "prompt_tokens": 10,
        "completion_tokens": 2,
        "total_tokens": 12,
        "latency_ms": 5,
        "estimated_cost_usd": 0.001,
        "cost_basis": "estimated",
    }

    metrics = StrategyExecutionMetrics.model_validate(stored)

    assert metrics.cached_prompt_tokens is None
    assert metrics.model_dump(mode="json") == stored


@pytest.mark.parametrize(("cached", "written"), [(9, 2), (11, 0), (0, 11)])
def test_more_cached_and_written_tokens_than_the_prompt_had_are_refused(
    cached: int,
    written: int,
) -> None:
    with pytest.raises(ValidationError) as raised:
        StrategyExecutionMetrics(
            prompt_tokens=10,
            completion_tokens=0,
            cached_prompt_tokens=cached or None,
            cache_write_prompt_tokens=written or None,
        )

    assert "A call cannot have more cached or written prompt tokens than prompt tokens." in str(
        raised.value
    )


def test_the_service_api_shows_a_steps_cached_tokens() -> None:
    metrics = recorded(8_000, 1_000)
    shown = StepMetrics(**metrics.model_dump(include=set(StepMetrics.model_fields)))

    assert (shown.cached_prompt_tokens, shown.cache_write_prompt_tokens) == (8_000, 1_000)
    assert (
        StepMetrics(
            **recorded(0, 0).model_dump(include=set(StepMetrics.model_fields))
        ).cached_prompt_tokens
        is None
    )


# Judges


def judging(
    *calls: object,
) -> EvaluationResult:
    """Return a semantic evaluation whose judges' calls are as given."""

    return EvaluationResult(
        evaluator_name="semantic",
        score=1.0,
        status=EvaluationStatus.PASSED,
        reason="It matches.",
        evidence=(EvaluationEvidence(label="judge_calls", value=list(calls)),),  # type: ignore[arg-type]
    )


def test_a_judge_calls_usage_reads_its_tokens_and_the_cached_ones_it_named() -> None:
    named = call("anthropic/claude-opus-5-5", 0.02, "estimated")

    assert isinstance(named, dict)
    assert isinstance(named["usage"], dict)

    named["usage"]["cached_prompt_tokens"] = 6
    named["usage"]["cache_write_prompt_tokens"] = 1

    (usage,) = judge_call_usages(judging(named))

    assert (
        usage.prompt_tokens,
        usage.completion_tokens,
        usage.cached_prompt_tokens,
        usage.cache_write_prompt_tokens,
    ) == (10, 2, 6, 1)


def test_a_judge_call_recorded_before_1_8_reads_no_cached_tokens() -> None:
    (usage,) = judge_call_usages(judging(call("xai/grok-5", 0.02, "estimated")))

    assert (usage.prompt_tokens, usage.completion_tokens) == (10, 2)
    assert (usage.cached_prompt_tokens, usage.cache_write_prompt_tokens) == (None, None)
    assert usage.cost_usd == 0.02


def test_a_judge_call_records_the_cached_tokens_its_reply_named() -> None:
    judge = JudgeEntry(provider="anthropic", model="claude-opus-5-5")
    reply = asyncio.run(Cached(6_000, 500).complete(Prompt(text="Judge.")))

    recorded_call = _judge_call(judge, status="verdict", detail=None, response=reply)

    assert isinstance(recorded_call, dict)
    assert recorded_call["usage"] == {
        "prompt_tokens": 10_000,
        "completion_tokens": 500,
        "total_tokens": 10_500,
        "latency_ms": 40,
        "estimated_cost_usd": 0.03,
        "cost_basis": "estimated",
        "cached_prompt_tokens": 6_000,
        "cache_write_prompt_tokens": 500,
    }

    uncached = asyncio.run(Cached(0, 0).complete(Prompt(text="Judge.")))
    plain = _judge_call(judge, status="verdict", detail=None, response=uncached)

    assert isinstance(plain, dict)
    assert isinstance(plain["usage"], dict)
    assert "cached_prompt_tokens" not in plain["usage"]
    assert "cache_write_prompt_tokens" not in plain["usage"]


# Decisions


def test_a_decision_step_records_the_effort_its_model_was_asked_for() -> None:
    strategy = ContextDecisionStrategy(
        metadata=StrategyMetadata(
            id=UUID("c1620000-0000-4000-8000-000000000302"),
            name="triage",
            description="Triage.",
            version="1.0.0",
        ),
        template=PromptTemplate(text="A parcel arrived crushed."),
        questions=(PredicateQuestion(name="damaged", instructions="Is it damaged?"),),
        decision_model=TriageModel(),
        model_binding=ModelBinding(identifier=f"{JEV}@high"),
    )

    outcome = asyncio.run(strategy.run(Context()))

    assert outcome.metrics is not None
    assert outcome.metrics.effort == "high"
    assert outcome.metrics.model_identifier == f"{JEV}@high"
