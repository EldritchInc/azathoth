"""Contract tests that the service API writes every model call to the spend ledger (ADR 0164)."""

from collections.abc import Iterator

import pytest

from azathoth import api
from azathoth.budgets import tokens_at_most
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import DeterministicLanguageModel, LanguageModelRegistry
from tests.api.test_check import (
    ALPHA,
    ANSWER_STEP_ID,
    WORKFLOW_ID,
    StaticDirectory,
    document,
    identifier,
)
from tests.api.test_embeddings import CLAIMS, EMBEDDER, FailingEmbeddingModel, instance_of
from tests.api.test_restricted_runs import context_step


@pytest.fixture
def served(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance with Alpha in its portfolio, and a workflow asking it."""

    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory((ALPHA,)),),
        language_models=LanguageModelRegistry(
            {
                identifier(ALPHA): DeterministicLanguageModel(
                    provider=ALPHA.provider, model=ALPHA.model
                )
            }
        ),
    ) as instance:
        instance.portfolio.add(identifier(ALPHA))
        instance.workflows.import_document(document(context_step()))

        yield instance


def test_a_runs_call_is_written_with_its_step_and_its_root(
    served: api.Azathoth,
    location: str,
) -> None:
    run = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))

    (call,) = open_repositories(location).model_spend.calls()

    assert (call.kind, call.asked, call.provider, call.model) == (
        "completion",
        identifier(ALPHA),
        ALPHA.provider,
        ALPHA.model,
    )
    assert (call.run_id, call.step_id, call.attempt, call.root_run_id) == (
        run.run_id,
        ANSWER_STEP_ID,
        1,
        run.run_id,
    )
    assert (call.cost_usd, call.cost_basis) == (0.0, "billed")
    assert call.ceiling_usd is None


def test_every_run_writes_its_own_calls(
    served: api.Azathoth,
    location: str,
) -> None:
    first = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 412"))
    second = served.runs.run(WORKFLOW_ID, input=api.RunInput(payload="claim 413"))

    ledger = open_repositories(location).model_spend

    assert [call.run_id for call in ledger.calls()] == [first.run_id, second.run_id]
    assert [call.run_id for call in ledger.calls(root_run_id=second.run_id)] == [second.run_id]


def test_an_embedding_is_written_outside_any_step(
    location: str,
) -> None:
    with instance_of(location) as instance:
        instance.models.embed(EMBEDDER.identifier, CLAIMS)

    (call,) = open_repositories(location).model_spend.calls()

    assert (call.kind, call.asked, call.prompt_tokens) == (
        "embedding",
        EMBEDDER.identifier,
        sum(len(claim.split()) for claim in CLAIMS),
    )
    assert (call.run_id, call.root_run_id) == (None, None)
    assert call.ceiling_usd == pytest.approx(
        sum(tokens_at_most(claim) for claim in CLAIMS) * 0.02 / 1_000_000
    )


def test_an_embedding_that_fails_is_written_nowhere(
    location: str,
) -> None:
    with (
        instance_of(location, FailingEmbeddingModel()) as instance,
        pytest.raises(api.ProviderUnavailableError),
    ):
        instance.models.embed(EMBEDDER.identifier, CLAIMS)

    assert open_repositories(location).model_spend.calls() == ()
