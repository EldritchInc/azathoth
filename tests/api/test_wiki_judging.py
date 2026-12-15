"""Contract tests for judging what waits in the wiki through the service API (ADR 0169).

`wiki.judge` runs the judge the wiki names, as its production revision,
on each waiting submission, oldest first: one production run each, given
a `JudgeInput`, labelled as the submission's evidence, and allowed only
the role's models. An answer that is a verdict is kept with its run; a run
that fails, or answers with no verdict, is kept as an attempt, and that
judge revision does not try that submission again unless asked to retry.
A budget's refusal ends the pass. A receipt lists the attempts, and
`wiki.waiting` says what a pass would judge next, running nothing. A
verdict's reasons rest on everything its judge was given, which labels the
judge's run and the receipt; a receipt asked for without them shows the
decision only. Once through, a pass makes again each submission whose
verdict is broken, a claim it rested on having stopped standing, for the
next pass to judge again. Readings, pages and receipts flag what is under
review, with why.
"""

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import pytest

from azathoth import api
from azathoth.context import RUN_MODELS_EVENT_TYPE, RunModels, run_models
from azathoth.persistence.repositories import open_repositories
from azathoth.providers import (
    DeterministicLanguageModel,
    LanguageModelRegistry,
    ModelModality,
    ModelPricing,
    ProviderModel,
)
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    CONTRACT_SCHEMAS,
    ClaimEndKind,
    JudgeInput,
    JudgeRevision,
    JudgingAttemptOutcome,
    ReceiptState,
    ReviewState,
    Submission,
    SubmissionKind,
    VerdictDecision,
    WikiJudging,
    WikiRole,
)
from tests.api.test_check import StaticDirectory, document, fixed_to, identifier
from tests.api.test_invoke import promote
from tests.api.test_restricted_runs import context_step
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import ROUTE

ACCEPT = '{"decision": "accept", "kind": "new_fact"}'

REJECT = '{"decision": "reject", "reason": "A rumour."}'

NO_KIND = '{"decision": "accept"}'


def answering(
    name: str,
    answer: str,
    **fields: Any,
) -> tuple[ProviderModel, DeterministicLanguageModel]:
    """Return a served language model, and what answers as it, with `answer` every time."""

    served = ProviderModel(
        provider="provider-a", model=f"example/{name}", display_name=name.title(), **fields
    )

    return served, DeterministicLanguageModel(
        provider=served.provider, model=served.model, response_text=answer
    )


MODELS = {
    "accepting": answering("accepting", ACCEPT),
    "rejecting": answering("rejecting", REJECT),
    "unfit": answering("unfit", NO_KIND),
    "rambling": answering("rambling", "I think it is true."),
    "priced": answering(
        "priced",
        ACCEPT,
        pricing=ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0),
    ),
}

JEV = ProviderModel(
    provider="provider-a",
    model="typesafe/jev",
    display_name="Jev",
    input_modalities=frozenset({ModelModality.TEXT}),
    output_modalities=frozenset({ModelModality.DECISION}),
)

JUDGES = {
    name: UUID(f"c1680000-0000-4000-8000-0000000005{index:02d}")
    for index, name in enumerate(MODELS, start=1)
}
"""A judge workflow asking each model."""


def judge_document(
    name: str,
) -> dict[str, Any]:
    """Return a judge workflow whose one step asks the named model for its verdict as JSON."""

    step = context_step(fixed_to(identifier(MODELS[name][0])))
    specification = step["specification"]

    assert isinstance(specification, dict)

    specification["output_format"] = "json"
    judging: dict[str, Any] = document(step)
    judging["metadata"]["id"] = str(JUDGES[name])
    judging["input_schema"] = CONTRACT_SCHEMAS[WikiRole.JUDGE]["input"]
    judging["output_schema"] = CONTRACT_SCHEMAS[WikiRole.JUDGE]["output"]

    return judging


@pytest.fixture
def judging(
    location: str,
) -> Iterator[api.Azathoth]:
    """Return an instance holding a judge workflow for each model, and Jev, each authorized."""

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
            instance.workflows.import_document(judge_document(name))

        yield instance


def judged_by(
    instance: api.Azathoth,
    location: str,
    name: str,
    *,
    promoted: bool = True,
    models: tuple[str, ...] | None = None,
) -> JudgeRevision:
    """Name the judge asking a model, with that model and Jev, and promote it."""

    instance.wiki.set_workflow(
        WikiRole.JUDGE,
        JUDGES[name],
        judge_models=models or (identifier(MODELS[name][0]),),
        decision_models=(identifier(JEV),),
    )

    if promoted:
        promote(location, JUDGES[name])

    return JudgeRevision(workflow_id=JUDGES[name], revision=1)


def submitted(
    instance: api.Azathoth,
    said: str,
    sensitivity: Sensitivity | None = None,
    *,
    scope: str = "",
) -> UUID:
    """Submit a claim of the route in a scope on evidence saying something; return its ID.

    Each submission of a test claims its own scope, so accepting each as a
    new fact fits what stands.
    """

    made = instance.wiki.submit(
        Submission(
            subjects=(ROUTE,),
            claims=(claim(scope=scope),),
            evidence=(evidence(content={"said": said}),),
        ),
        sensitivity=sensitivity,
    )

    return made.receipt.submission_id


# Judging


def test_each_waiting_submission_is_judged_oldest_first_and_kept_with_its_run(
    judging: api.Azathoth,
    location: str,
) -> None:
    judge = judged_by(judging, location, "accepting")
    first = submitted(judging, "Take Neptune Ave.")
    second = submitted(judging, "Ocean Pkwy in winter.", scope="winter")

    passed = judging.wiki.judge()

    assert [each.submission_id for each in passed.judged] == [first, second]
    assert {each.decision for each in passed.judged} == {VerdictDecision.ACCEPT}
    assert (passed.failed, passed.skipped, passed.stopped, passed.waiting) == ((), (), None, 0)

    repositories = open_repositories(location)
    kept = repositories.wiki.verdict(first)

    assert kept is not None
    assert kept.verdict.judge == judge
    assert kept.run_id == passed.judged[0].run_id
    assert judging.wiki.receipt(first).receipt.state == ReceiptState.ACCEPTED


def test_a_rejection_is_kept_with_its_reason(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "rejecting")
    rumour = submitted(judging, "Take the boardwalk.")

    (rejected,) = judging.wiki.judge().judged
    receipt = judging.wiki.receipt(rumour).receipt

    assert rejected.decision == VerdictDecision.REJECT
    assert receipt.state == ReceiptState.REJECTED
    assert receipt.verdict is not None and receipt.verdict.reason == "A rumour."

    withheld = judging.wiki.receipt(rumour, reasons=False).receipt

    assert (withheld.state, withheld.verdict, withheld.withheld) == (
        ReceiptState.REJECTED,
        None,
        True,
    )
    assert withheld.decided_at == receipt.decided_at


def test_a_judge_run_is_given_its_input_and_may_use_only_its_roles_models(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")
    waiting = submitted(judging, "Take Neptune Ave.")

    (judged,) = judging.wiki.judge().judged
    assert judged.run_id is not None

    run = open_repositories(location).runs.get(judged.run_id)

    assert run is not None
    assert run_models(run.initial_context) == RunModels(
        language=(identifier(MODELS["accepting"][0]),), decision=(identifier(JEV),)
    )
    assert run.initial_context.by_type(RUN_MODELS_EVENT_TYPE)

    (received,) = run.initial_context.by_type("workflow.input.received")
    given = JudgeInput.model_validate(received.payload["input"])

    assert given.submission.id == waiting
    assert given.models.judge_models == (identifier(MODELS["accepting"][0]),)


def test_a_limit_judges_that_many_and_says_how_many_wait(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")
    submitted(judging, "Take Neptune Ave.")
    submitted(judging, "Ocean Pkwy in winter.", scope="winter")

    passed = judging.wiki.judge(limit=1)

    assert (len(passed.judged), passed.waiting) == (1, 1)
    assert len(judging.wiki.judge().judged) == 1


def test_nothing_waiting_is_a_pass_that_judges_nothing(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")

    assert judging.wiki.judge() == api.WikiJudgingPass(
        judged=(), failed=(), skipped=(), stopped=None, waiting=0
    )


# Attempts


def test_an_answer_that_is_no_verdict_is_kept_as_an_attempt_and_not_tried_again(
    judging: api.Azathoth,
    location: str,
) -> None:
    judge = judged_by(judging, location, "unfit")
    waiting = submitted(judging, "Take Neptune Ave.")

    (attempt,) = judging.wiki.judge().failed

    assert (attempt.submission_id, attempt.judge, attempt.attempt) == (waiting, judge, 1)
    assert attempt.outcome == JudgingAttemptOutcome.UNFIT
    assert attempt.message == "An acceptance names the kind it accepts."
    assert attempt.run_id is not None

    receipt = judging.wiki.receipt(waiting)

    assert receipt.receipt.state == ReceiptState.WAITING
    assert receipt.attempts == (attempt,)

    again = judging.wiki.judge()

    assert (again.judged, again.failed, again.skipped, again.waiting) == ((), (), (waiting,), 1)

    retried = judging.wiki.judge(retry=True)

    assert [each.attempt for each in retried.failed] == [2]
    assert [each.attempt for each in judging.wiki.receipt(waiting).attempts] == [1, 2]


def test_a_failed_run_is_kept_as_an_attempt_saying_why(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "rambling")
    submitted(judging, "Take Neptune Ave.")

    (attempt,) = judging.wiki.judge().failed

    assert attempt.outcome == JudgingAttemptOutcome.FAILED
    assert attempt.message


def test_a_new_judge_revision_tries_what_an_earlier_one_could_not(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "unfit")
    waiting = submitted(judging, "Take Neptune Ave.")
    judging.wiki.judge()

    judged_by(judging, location, "accepting")

    assert [each.submission_id for each in judging.wiki.judge().judged] == [waiting]


def test_restricted_evidence_is_judged_as_a_restricted_run(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")
    submitted(judging, "Ada takes Neptune Ave.", Sensitivity.RESTRICTED)

    (attempt,) = judging.wiki.judge().failed

    assert attempt.outcome == JudgingAttemptOutcome.FAILED
    assert "cannot receive restricted input" in attempt.message


def test_a_budgets_refusal_ends_the_pass_and_leaves_the_submission_to_try_again(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "priced")
    first = submitted(judging, "Take Neptune Ave.")
    submitted(judging, "Ocean Pkwy in winter.", scope="winter")
    judging.budgets.set("day", 0.01)

    passed = judging.wiki.judge()

    assert passed.judged == ()
    assert passed.stopped is not None and "past the budget per day of $0.01" in passed.stopped
    assert [(each.submission_id, each.outcome) for each in passed.failed] == [
        (first, JudgingAttemptOutcome.REFUSED)
    ]
    assert passed.waiting == 2

    judging.budgets.clear("day")

    assert len(judging.wiki.judge().judged) == 2


# Refusals


def test_no_pass_runs_without_a_judge_in_production(
    judging: api.Azathoth,
    location: str,
) -> None:
    with pytest.raises(api.NotFoundError, match="The wiki names no judge."):
        judging.wiki.judge()

    judged_by(judging, location, "accepting", promoted=False)

    with pytest.raises(
        api.ConflictError, match=f"Judge workflow {JUDGES['accepting']} is not in production."
    ):
        judging.wiki.judge()


def test_no_pass_runs_when_the_judge_asks_a_model_its_role_does_not_name(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting", models=(identifier(MODELS["rejecting"][0]),))
    submitted(judging, "Take Neptune Ave.")

    with pytest.raises(api.ConflictError) as refused:
        judging.wiki.judge()

    assert str(refused.value) == (
        f"Judge revision 1 of workflow {JUDGES['accepting']} asks "
        f"{identifier(MODELS['accepting'][0])}, which the judge's models do not name."
    )
    assert open_repositories(location).wiki.waiting()


def test_a_limit_is_at_least_1(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")

    with pytest.raises(api.InvalidArgumentError, match="at least 1"):
        judging.wiki.judge(limit=0)


# Judging again


def decided_directly(
    location: str,
    submission_id: UUID,
    **changes: Any,
) -> UUID:
    """Accept a submission outside any pass, the verdict changed as asked; return its claim."""

    wiki = open_repositories(location).wiki
    WikiJudging(wiki).record_verdict(submission_id, verdict(**changes), judge=JUDGE)
    (made,) = [
        history.record.id
        for history in wiki.history(SUBJECT)
        if history.record.submission_id == submission_id
    ]

    return made


def test_a_pass_makes_a_broken_verdict_again_and_the_next_pass_judges_it(
    judging: api.Azathoth,
    location: str,
) -> None:
    base = decided_directly(location, submitted(judging, "Take Neptune Ave."))
    leaning = submitted(judging, "Ocean Pkwy in winter.", scope="winter")
    old = decided_directly(location, leaning, rests_on=(base,))
    decided_directly(
        location, submitted(judging, "Neptune Ave is closed."), kind=SubmissionKind.CORRECTION
    )
    judged_by(judging, location, "accepting")

    passed = judging.wiki.judge()
    (again,) = passed.rejudging

    assert passed.judged == ()
    assert (again.rejudges, again.broken_by.claim_id) == (leaning, base)
    assert passed.waiting == 1

    rejudged = judging.wiki.judge()

    assert [each.submission_id for each in rejudged.judged] == [again.submission_id]
    assert (rejudged.rejudging, rejudged.waiting) == ((), 0)

    ended = open_repositories(location).wiki.claim(old)

    assert ended is not None and ended.end is not None
    assert (ended.end.kind, ended.end.by) == (ClaimEndKind.REJUDGED, again.submission_id)
    assert judging.wiki.receipt(again.submission_id).receipt.state == ReceiptState.ACCEPTED


def broken(
    judging: api.Azathoth,
    location: str,
    sensitivity: Sensitivity | None = None,
) -> tuple[UUID, UUID]:
    """Accept a claim resting on one a correction then supersedes; return it and its claim.

    The correction's evidence is labelled `sensitivity`.
    """

    base = decided_directly(location, submitted(judging, "Take Neptune Ave."))
    leaning = submitted(judging, "Ocean Pkwy in winter.", scope="winter")
    old = decided_directly(location, leaning, rests_on=(base,))
    decided_directly(
        location,
        submitted(judging, "Neptune Ave is closed.", sensitivity),
        kind=SubmissionKind.CORRECTION,
    )

    return leaning, old


def test_a_reading_flags_what_is_under_review_with_why(
    judging: api.Azathoth,
    location: str,
) -> None:
    leaning, old = broken(judging, location)

    (review,) = judging.wiki.read(SUBJECT, scope="winter").under_review

    assert (review.submission_id, review.claims, review.state) == (
        leaning,
        (old,),
        ReviewState.BROKEN,
    )
    assert review.broken_by is not None and review.broken_by.kind == ClaimEndKind.SUPERSEDED

    judged_by(judging, location, "accepting")
    (again,) = judging.wiki.judge().rejudging
    receipt = judging.wiki.receipt(leaning)

    assert receipt.under_review is not None
    assert (receipt.under_review.state, receipt.under_review.rejudging) == (
        ReviewState.REJUDGING,
        again.submission_id,
    )
    assert judging.wiki.receipt(again.submission_id).rejudges == leaning

    page = judging.wiki.page(SUBJECT)

    assert [each.submission_id for each in page.under_review] == [leaning]

    judging.wiki.judge()

    assert judging.wiki.read(SUBJECT, scope="winter").under_review == ()
    assert judging.wiki.receipt(leaning).under_review is None


def test_why_rests_on_restricted_evidence_labels_what_shows_it(
    judging: api.Azathoth,
    location: str,
) -> None:
    leaning, _ = broken(judging, location, Sensitivity.RESTRICTED)

    assert judging.wiki.receipt(leaning).sensitivity == Sensitivity.RESTRICTED

    withheld = judging.wiki.receipt(leaning, reasons=False)

    assert withheld.sensitivity is None
    assert withheld.under_review is not None
    assert (withheld.under_review.state, withheld.under_review.broken_by) == (
        ReviewState.BROKEN,
        None,
    )


# What waits


def test_what_waits_is_named_oldest_first_and_nothing_runs(
    judging: api.Azathoth,
    location: str,
) -> None:
    judge = judged_by(judging, location, "accepting")
    first = submitted(judging, "Take Neptune Ave.")
    second = submitted(judging, "Ocean Pkwy in winter.", scope="winter")

    shown = judging.wiki.waiting()

    assert shown == api.WikiWaiting(
        role=WikiRole.JUDGE,
        workflow=judge,
        next=(first, second),
        skipped=(),
        waiting=2,
        sensitivity=None,
    )
    assert judging.wiki.waiting(limit=1).next == (first,)
    assert judging.wiki.receipt(first).receipt.state == ReceiptState.WAITING


def test_what_a_judge_revision_could_not_judge_is_skipped_unless_retried(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "unfit")
    first = submitted(judging, "Take Neptune Ave.")
    judging.wiki.judge()
    second = submitted(judging, "Ocean Pkwy in winter.", scope="winter")

    shown = judging.wiki.waiting()

    assert (shown.next, shown.skipped, shown.waiting) == ((second,), (first,), 2)
    assert judging.wiki.waiting(retry=True).next == (first, second)
    assert judging.wiki.judge().skipped == (first,)


def test_with_no_judge_in_production_everything_waiting_is_next(
    judging: api.Azathoth,
    location: str,
) -> None:
    waiting = submitted(judging, "Take Neptune Ave.")

    assert judging.wiki.waiting() == api.WikiWaiting(
        role=WikiRole.JUDGE, workflow=None, next=(waiting,), skipped=(), waiting=1, sensitivity=None
    )

    judged_by(judging, location, "accepting", promoted=False)

    assert judging.wiki.waiting().workflow is None


def test_what_waits_names_the_most_sensitive_label_a_pass_would_judge(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "accepting")
    submitted(judging, "Take Neptune Ave.")
    submitted(judging, "Ada takes Neptune Ave.", Sensitivity.RESTRICTED, scope="ada")

    assert judging.wiki.waiting().sensitivity == Sensitivity.RESTRICTED
    assert judging.wiki.waiting(limit=1).sensitivity is None


def test_a_look_at_what_waits_takes_a_limit_of_at_least_1(
    judging: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="at least 1"):
        judging.wiki.waiting(limit=0)


# What a verdict's reasons rest on


def accepted_restricted(
    instance: api.Azathoth,
    location: str,
) -> UUID:
    """Keep a claim of the route accepted on restricted evidence; return its submission."""

    kept = submitted(instance, "Ada takes Neptune Ave.", Sensitivity.RESTRICTED)
    WikiJudging(open_repositories(location).wiki).record_verdict(kept, verdict(), judge=JUDGE)

    return kept


def test_a_judge_run_is_labelled_by_everything_it_is_given(
    judging: api.Azathoth,
    location: str,
) -> None:
    accepted_restricted(judging, location)
    judged_by(judging, location, "accepting")
    submitted(judging, "Take Surf Ave.")

    assert judging.wiki.waiting().sensitivity == Sensitivity.RESTRICTED

    (attempt,) = judging.wiki.judge().failed

    assert "cannot receive restricted input" in attempt.message


def test_a_receipt_is_labelled_by_what_its_reasons_rest_on_unless_they_are_withheld(
    judging: api.Azathoth,
    location: str,
) -> None:
    accepted_restricted(judging, location)
    open_word = submitted(judging, "Take Surf Ave.")
    WikiJudging(open_repositories(location).wiki).record_verdict(
        open_word,
        verdict(decision=VerdictDecision.REJECT, kind=None, reason="Ada says otherwise."),
        judge=JUDGE,
    )

    told = judging.wiki.receipt(open_word)
    withheld = judging.wiki.receipt(open_word, reasons=False)

    assert told.sensitivity == Sensitivity.RESTRICTED
    assert told.receipt.verdict is not None
    assert withheld.sensitivity is None
    assert (withheld.receipt.state, withheld.receipt.withheld) == (ReceiptState.REJECTED, True)
    assert judging.wiki.read(ROUTE.id, scope="").sensitivity == Sensitivity.RESTRICTED


def test_a_submission_made_again_says_what_was_decided_and_withholds_why(
    judging: api.Azathoth,
    location: str,
) -> None:
    judged_by(judging, location, "rejecting")
    made = Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(),))
    judging.wiki.submit(made)
    judging.wiki.judge()

    again = judging.wiki.submit(made)

    assert again.times_submitted == 2
    assert (again.receipt.state, again.receipt.verdict, again.receipt.withheld) == (
        ReceiptState.REJECTED,
        None,
        True,
    )
