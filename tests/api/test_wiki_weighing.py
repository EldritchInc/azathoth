"""Contract tests for weighing what stands in the wiki through the service API (ADR 0169).

`wiki.weigh` runs the weigher the wiki names, as its production revision,
on each claim that stands and is due a weight, oldest first: one with no
weight of its evidence for that revision, or whose evidence was seen twice
as often as when weighed. Each is given a `WeighInput`, labelled as the
evidence it is given, and allowed only the role's models; its weight is
kept with its run. A run that fails, or answers with no weight, is kept as
an attempt, and that revision does not try the claim again unless asked to
retry. A budget's refusal ends the pass, and `wiki.waiting` with the
weigher's role names what a pass would weigh, running nothing.
"""

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.api.wiki import access_of
from azathoth.context import RunModels, run_models
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import LanguageModelRegistry, ModelPricing
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    CONTRACT_SCHEMAS,
    ClaimStanding,
    JudgingAttemptOutcome,
    WeighInput,
    WikiJudging,
    WikiRole,
    WorkflowRevision,
)
from tests.api.test_check import StaticDirectory, document, fixed_to, identifier
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step
from tests.api.test_wiki_judging import JEV, answering, submitted
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, verdict

WEIGHT = '{"weight": {"trust": 3}}'

MODELS = {
    "weighing": answering("weighing", WEIGHT),
    "heft": answering("heft", '{"heft": 3}'),
    "rambling": answering("rambling", "It weighs a lot."),
    "priced": answering(
        "priced",
        WEIGHT,
        pricing=ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0),
    ),
}

WEIGHERS = {
    name: UUID(f"c1680000-0000-4000-8000-0000000007{index:02d}")
    for index, name in enumerate(MODELS, start=1)
}
"""A weigher workflow asking each model."""


def weigher_document(
    name: str,
) -> dict[str, Any]:
    """Return a weigher workflow whose one step asks the named model for its weight as JSON."""

    step = context_step(fixed_to(identifier(MODELS[name][0])))
    specification = step["specification"]

    assert isinstance(specification, dict)

    specification["output_format"] = "json"
    weighing: dict[str, Any] = document(step)
    weighing["metadata"]["id"] = str(WEIGHERS[name])
    weighing["input_schema"] = CONTRACT_SCHEMAS[WikiRole.WEIGHER]["input"]
    weighing["output_schema"] = CONTRACT_SCHEMAS[WikiRole.WEIGHER]["output"]

    return weighing


@pytest.fixture
def weighing(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance holding a weigher workflow for each model, and Jev, each authorized."""

    with api.Azathoth(
        open_repositories(location),
        directories=(StaticDirectory((*(served for served, _ in MODELS.values()), JEV)),),
        language_models=LanguageModelRegistry(
            {identifier(served): answers for served, answers in MODELS.values()}
        ),
    ) as instance:
        for served, _ in MODELS.values():
            instance.portfolio.add(identifier(served))

        instance.portfolio.add(identifier(JEV))

        for name in MODELS:
            instance.workflows.import_document(weigher_document(name))

        yield instance


def weighed_by(
    instance: api.Azathoth,
    location: str,
    name: str,
    *,
    promoted: bool = True,
    models: tuple[str, ...] | None = None,
) -> WorkflowRevision:
    """Name the weigher asking a model, with that model and Jev, and promote it."""

    instance.wiki.set_workflow(
        WikiRole.WEIGHER,
        WEIGHERS[name],
        judge_models=models or (identifier(MODELS[name][0]),),
        decision_models=(identifier(JEV),),
    )

    if promoted:
        promote(location, WEIGHERS[name])

    return WorkflowRevision(workflow_id=WEIGHERS[name], revision=1)


def standing(
    instance: api.Azathoth,
    location: str,
    said: str,
    sensitivity: Sensitivity | None = None,
    *,
    scope: str = "",
) -> UUID:
    """Submit a claim on evidence saying something and accept it; return the claim's ID."""

    submission_id = submitted(instance, said, sensitivity, scope=scope)
    wiki = open_repositories(location).wiki
    WikiJudging(wiki).record_verdict(submission_id, verdict(), judge=JUDGE)

    (made,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == submission_id
    ]

    return made


# Weighing


def test_each_claim_due_is_weighed_oldest_first_and_its_weight_kept_with_its_run(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weigher = weighed_by(weighing, location, "weighing")
    first = standing(weighing, location, "Take Neptune Ave.")
    second = standing(weighing, location, "Ocean Pkwy in winter.", scope="winter")

    passed = weighing.wiki.weigh()

    assert [each.claim_id for each in passed.weighed] == [first, second]
    assert (passed.failed, passed.skipped, passed.stopped, passed.due) == ((), (), None, 0)

    kept = WikiJudging(open_repositories(location).wiki).weight(first, weigher=weigher)

    assert kept is not None
    assert (kept.weight, kept.seen, kept.view) == ({"trust": 3}, 1, "")
    assert kept.run_id == passed.weighed[0].run_id


def test_a_claim_weighed_is_not_due_until_its_evidence_is_seen_twice_as_often(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weigher = weighed_by(weighing, location, "weighing")
    claim_id = standing(weighing, location, "Take Neptune Ave.")
    weighing.wiki.weigh()

    assert weighing.wiki.weigh() == api.WikiWeighingPass(
        weighed=(), failed=(), skipped=(), stopped=None, due=0
    )

    submitted(weighing, "Take Neptune Ave.")

    assert weighing.wiki.waiting(role=WikiRole.WEIGHER).next == (claim_id,)
    assert [each.claim_id for each in weighing.wiki.weigh().weighed] == [claim_id]

    kept = WikiJudging(open_repositories(location).wiki).weight(claim_id, weigher=weigher)

    assert kept is not None and kept.seen == 2

    submitted(weighing, "Take Neptune Ave.")

    assert weighing.wiki.waiting(role=WikiRole.WEIGHER).waiting == 0


def test_a_weigher_run_is_given_its_input_and_may_use_only_its_roles_models(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing")
    claim_id = standing(weighing, location, "Take Neptune Ave.")

    (weighed,) = weighing.wiki.weigh().weighed
    assert weighed.run_id is not None

    run = open_repositories(location).runs.get(weighed.run_id)

    assert run is not None
    assert run_models(run.initial_context) == RunModels(
        language=(identifier(MODELS["weighing"][0]),), decision=(identifier(JEV),)
    )

    (received,) = run.initial_context.by_type("workflow.input.received")
    given = WeighInput.model_validate(received.payload["input"])

    assert given.claim.record.id == claim_id
    assert given.models.judge_models == (identifier(MODELS["weighing"][0]),)


def test_a_steps_recall_gives_the_weight_of_the_weigher_in_production(
    weighing: api.Azathoth,
    location: str,
) -> None:
    standing(weighing, location, "Take Neptune Ave.")
    access = access_of(open_repositories(location))

    (before,) = access.recall("The way home from NetCost", step=None).matches[0].veracity

    weigher = weighed_by(weighing, location, "weighing")
    weighing.wiki.weigh()
    (after,) = access.recall("The way home from NetCost", step=None).matches[0].veracity

    assert (before.confidence, before.weighed_by) == (None, None)
    assert (after.confidence, after.weighed_by) == ({"trust": 3}, weigher)


def test_a_limit_weighs_that_many_and_says_how_many_are_still_due(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing")
    standing(weighing, location, "Take Neptune Ave.")
    standing(weighing, location, "Ocean Pkwy in winter.", scope="winter")

    passed = weighing.wiki.weigh(limit=1)

    assert (len(passed.weighed), passed.due) == (1, 1)
    assert len(weighing.wiki.weigh().weighed) == 1


# Attempts


def test_a_run_answering_with_no_weight_is_kept_as_an_attempt_and_not_tried_again(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weigher = weighed_by(weighing, location, "heft")
    claim_id = standing(weighing, location, "Take Neptune Ave.")

    (attempt,) = weighing.wiki.weigh().failed

    assert (attempt.claim_id, attempt.weigher, attempt.attempt) == (claim_id, weigher, 1)
    assert attempt.outcome == JudgingAttemptOutcome.FAILED
    assert attempt.run_id is not None
    assert attempt.message.startswith("The workflow's result does not match its output schema")
    assert open_repositories(location).wiki_weighing_attempts.attempts(claim_id) == (attempt,)

    again = weighing.wiki.weigh()

    assert (again.weighed, again.failed, again.skipped, again.due) == ((), (), (claim_id,), 1)
    assert [each.attempt for each in weighing.wiki.weigh(retry=True).failed] == [2]


def test_a_failed_run_is_kept_as_an_attempt_saying_why(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "rambling")
    standing(weighing, location, "Take Neptune Ave.")

    (attempt,) = weighing.wiki.weigh().failed

    assert attempt.outcome == JudgingAttemptOutcome.FAILED
    assert attempt.message


def test_a_new_weigher_revision_weighs_what_an_earlier_one_could_not(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "heft")
    claim_id = standing(weighing, location, "Take Neptune Ave.")
    weighing.wiki.weigh()

    weighed_by(weighing, location, "weighing")

    assert [each.claim_id for each in weighing.wiki.weigh().weighed] == [claim_id]


def test_restricted_evidence_is_weighed_as_a_restricted_run(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing")
    standing(weighing, location, "Ada takes Neptune Ave.", Sensitivity.RESTRICTED)

    (attempt,) = weighing.wiki.weigh().failed

    assert attempt.outcome == JudgingAttemptOutcome.FAILED
    assert "cannot receive restricted input" in attempt.message


def test_a_budgets_refusal_ends_the_pass_and_leaves_the_claim_to_try_again(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "priced")
    first = standing(weighing, location, "Take Neptune Ave.")
    standing(weighing, location, "Ocean Pkwy in winter.", scope="winter")
    weighing.budgets.set("day", 0.01)

    passed = weighing.wiki.weigh()

    assert passed.weighed == ()
    assert passed.stopped is not None and "past the budget per day of $0.01" in passed.stopped
    assert [(each.claim_id, each.outcome) for each in passed.failed] == [
        (first, JudgingAttemptOutcome.REFUSED)
    ]
    assert passed.due == 2

    weighing.budgets.clear("day")

    assert len(weighing.wiki.weigh().weighed) == 2


# Refusals


def test_no_pass_runs_without_a_weigher_in_production(
    weighing: api.Azathoth,
    location: str,
) -> None:
    with pytest.raises(api.NotFoundError, match="The wiki names no weigher."):
        weighing.wiki.weigh()

    weighed_by(weighing, location, "weighing", promoted=False)

    with pytest.raises(
        api.ConflictError, match=f"Weigher workflow {WEIGHERS['weighing']} is not in production."
    ):
        weighing.wiki.weigh()


def test_no_pass_runs_when_the_weigher_asks_a_model_its_role_does_not_name(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing", models=(identifier(MODELS["heft"][0]),))
    standing(weighing, location, "Take Neptune Ave.")

    with pytest.raises(api.ConflictError) as refused:
        weighing.wiki.weigh()

    assert str(refused.value) == (
        f"Weigher revision 1 of workflow {WEIGHERS['weighing']} asks "
        f"{identifier(MODELS['weighing'][0])}, which the weigher's models do not name."
    )


def test_a_limit_is_at_least_1(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing")

    with pytest.raises(api.InvalidArgumentError, match="at least 1"):
        weighing.wiki.weigh(limit=0)


# What is due


def test_what_is_due_is_named_oldest_first_and_nothing_runs(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weigher = weighed_by(weighing, location, "weighing")
    first = standing(weighing, location, "Take Neptune Ave.")
    second = standing(weighing, location, "Ocean Pkwy in winter.", scope="winter")

    assert weighing.wiki.waiting(role=WikiRole.WEIGHER) == api.WikiWaiting(
        role=WikiRole.WEIGHER,
        workflow=weigher,
        next=(first, second),
        skipped=(),
        waiting=2,
        sensitivity=None,
    )
    assert weighing.wiki.waiting(role=WikiRole.WEIGHER, limit=1).next == (first,)
    assert WikiJudging(open_repositories(location).wiki).weight(first, weigher=weigher) is None


def test_what_a_weigher_revision_could_not_weigh_is_skipped_unless_retried(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "heft")
    first = standing(weighing, location, "Take Neptune Ave.")
    weighing.wiki.weigh()
    second = standing(weighing, location, "Ocean Pkwy in winter.", scope="winter")

    shown = weighing.wiki.waiting(role=WikiRole.WEIGHER)

    assert (shown.next, shown.skipped, shown.waiting) == ((second,), (first,), 2)
    assert weighing.wiki.waiting(role=WikiRole.WEIGHER, retry=True).next == (first, second)


def test_with_no_weigher_in_production_every_claim_that_stands_is_due(
    weighing: api.Azathoth,
    location: str,
) -> None:
    claim_id = standing(weighing, location, "Take Neptune Ave.")

    assert weighing.wiki.waiting(role=WikiRole.WEIGHER) == api.WikiWaiting(
        role=WikiRole.WEIGHER,
        workflow=None,
        next=(claim_id,),
        skipped=(),
        waiting=1,
        sensitivity=None,
    )


def test_what_is_due_names_the_most_sensitive_label_a_pass_would_weigh(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weighed_by(weighing, location, "weighing")
    standing(weighing, location, "Take Neptune Ave.")
    standing(weighing, location, "Ada takes Neptune Ave.", Sensitivity.RESTRICTED, scope="ada")

    assert weighing.wiki.waiting(role=WikiRole.WEIGHER).sensitivity == Sensitivity.RESTRICTED
    assert weighing.wiki.waiting(role=WikiRole.WEIGHER, limit=1).sensitivity is None


# What readers are told


def test_readings_and_pages_carry_each_claims_veracity_with_the_weighers_weight(
    weighing: api.Azathoth,
    location: str,
) -> None:
    weigher = weighed_by(weighing, location, "weighing")
    claim_id = standing(weighing, location, "Take Neptune Ave.")

    (before,) = weighing.wiki.read(SUBJECT).veracity

    assert (before.claim_id, before.standing, before.weighed_by) == (
        claim_id,
        ClaimStanding.ACCEPTED,
        None,
    )

    weighing.wiki.weigh()
    (read,) = weighing.wiki.read(SUBJECT).veracity
    (paged,) = weighing.wiki.page(SUBJECT).veracity

    assert (read.confidence, read.weighed_by) == ({"trust": 3}, weigher)
    assert paged == read
