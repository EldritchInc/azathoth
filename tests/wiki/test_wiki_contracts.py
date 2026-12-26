"""Tests for what the wiki's judge and weigher are given and must return (ADR 0169).

A judge is given its role's models, the submission with its evidence as
recorded and counted, what stands in each subject and scope it claims, and
the earlier submissions of its subjects that were rejected or found
insufficient; it returns a decision. A weigher is given its role's models,
a claim, the evidence it stands on and what stands in its scope, and
returns a weight. The schemas of each are published, and a workflow fits a
role when it takes every input the engine gives and may say every answer.
"""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from pydantic import JsonValue, ValidationError

from azathoth.wiki import (
    CONTRACT_SCHEMAS,
    InMemoryWikiRepository,
    JudgeInput,
    JudgeOutput,
    RoleModels,
    Submission,
    SubmissionKind,
    SubmissionRecord,
    VerdictDecision,
    WeighInput,
    WeighOutput,
    WikiJudging,
    WikiJudgingError,
    WikiRepository,
    WikiRole,
    contract_examples,
    contract_violations,
    evidence_digest,
    judge_input,
    weigh_input,
)
from azathoth.wiki.__main__ import main
from azathoth.workflows import WorkflowSpecification
from tests.api.test_runs import COUNT_STEP_ID, tool_step, workflow
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import ROUTE, submitted

ROOT = Path(__file__).parents[2]

SCHEMAS = ROOT / "docs" / "schemas"

MODELS = RoleModels(
    judge_models=("openrouter/example/alpha",), decision_models=("ai-gateway/typesafe/jev",)
)

JUDGE_WORKFLOW_ID = UUID("c1680000-0000-4000-8000-000000000101")

WEIGHER_WORKFLOW_ID = UUID("c1680000-0000-4000-8000-000000000102")


def fitting_workflow(
    role: WikiRole,
    workflow_id: UUID | None = None,
) -> dict[str, JsonValue]:
    """Return a workflow document declaring the role's published schemas, to name to it."""

    named = workflow_id or (JUDGE_WORKFLOW_ID if role == WikiRole.JUDGE else WEIGHER_WORKFLOW_ID)
    document = workflow(named, tool_step(COUNT_STEP_ID, "word_count"))
    document["input_schema"] = CONTRACT_SCHEMAS[role]["input"]
    document["output_schema"] = CONTRACT_SCHEMAS[role]["output"]

    return document


def specification(
    role: WikiRole,
    **changes: JsonValue,
) -> WorkflowSpecification:
    """Return a fitting workflow for a role, its schemas changed as asked."""

    return WorkflowSpecification.model_validate({**fitting_workflow(role), **changes})


@pytest.fixture
def wiki() -> WikiRepository:
    """Return a wiki where the route's way stands, and one rejection and one shortfall are kept."""

    kept = InMemoryWikiRepository()
    kept.add_subject(ROUTE)
    judging = WikiJudging(kept)
    first = submitted(kept, at=GIVEN)
    judging.record_verdict(first.id, verdict(), judge=JUDGE, now=GIVEN)
    rejected = submitted(kept, at=GIVEN + timedelta(hours=1))
    judging.record_verdict(
        rejected.id,
        verdict(decision=VerdictDecision.REJECT, kind=None, reason="A rumour."),
        judge=JUDGE,
        now=GIVEN + timedelta(hours=1, minutes=30),
    )
    short = submitted(kept, at=GIVEN + timedelta(hours=2))
    judging.record_verdict(
        short.id,
        verdict(decision=VerdictDecision.INSUFFICIENT, kind=None, missing=("A second source.",)),
        judge=JUDGE,
        now=GIVEN + timedelta(hours=2, minutes=30),
    )

    return kept


def waiting(
    wiki: WikiRepository,
) -> SubmissionRecord:
    """Submit a correction of the route's way and a claim of its winter way, to be judged."""

    return submitted(
        wiki,
        Submission(
            claims=(claim(), claim(scope="winter")),
            evidence=(evidence(content={"said": "Neptune Ave is closed; take Surf Ave."}),),
            kind=SubmissionKind.CORRECTION,
        ),
        at=GIVEN + timedelta(hours=3),
    )


# What a judge is given


def test_a_judge_is_given_the_submission_what_stands_and_earlier_refusals(
    wiki: WikiRepository,
) -> None:
    record = waiting(wiki)
    given = judge_input(wiki, record.id, MODELS, at=GIVEN + timedelta(hours=4))

    assert given.models == MODELS
    assert given.submission == record
    assert [(standing.subject_id, standing.scope) for standing in given.standing] == [
        (SUBJECT, ""),
        (SUBJECT, "winter"),
    ]
    assert given.standing[0].claim is not None
    assert given.standing[1].claim is None
    assert [earlier.verdict.verdict.decision for earlier in given.earlier] == [
        VerdictDecision.REJECT,
        VerdictDecision.INSUFFICIENT,
    ]
    assert all(earlier.submission.id != record.id for earlier in given.earlier)


def test_a_judge_is_not_given_what_was_refused_after_its_moment(
    wiki: WikiRepository,
) -> None:
    record = waiting(wiki)
    given = judge_input(wiki, record.id, MODELS, at=GIVEN + timedelta(hours=2))

    assert [earlier.verdict.verdict.decision for earlier in given.earlier] == [
        VerdictDecision.REJECT
    ]


def test_a_judge_is_given_only_a_submission_in_the_wiki(
    wiki: WikiRepository,
) -> None:
    missing = UUID("c1680000-0000-4000-8000-0000000001ff")

    with pytest.raises(WikiJudgingError, match=f"Submission {missing} is not in the wiki"):
        judge_input(wiki, missing, MODELS, at=GIVEN)


# What a judge returns


def test_a_judges_answer_becomes_a_verdict_naming_the_judge() -> None:
    answered = JudgeOutput(decision=VerdictDecision.ACCEPT, kind=SubmissionKind.CORRECTION)

    assert answered.verdict(JUDGE) == verdict(kind=SubmissionKind.CORRECTION)


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ({"decision": "accept"}, "names the kind it accepts"),
        ({"decision": "reject"}, "says why"),
        ({"decision": "insufficient"}, "told what is missing"),
    ],
)
def test_an_answer_that_is_no_verdict_is_refused(
    answer: dict[str, Any],
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        JudgeOutput.model_validate(answer).verdict(JUDGE)


def test_an_answer_says_nothing_but_a_decision() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        JudgeOutput.model_validate({"decision": "reject", "reason": "No.", "judge": "me"})


# What a weigher is given and returns


def test_a_weigher_is_given_a_claim_its_evidence_and_what_stands(
    wiki: WikiRepository,
) -> None:
    standing = wiki.standing(SUBJECT, "", GIVEN + timedelta(hours=4))

    assert standing.claim is not None

    given = weigh_input(wiki, standing.claim.id, MODELS, at=GIVEN + timedelta(hours=4))
    record = wiki.submission(standing.claim.submission_id)

    assert record is not None
    assert given.models == MODELS
    assert given.claim.record == standing.claim
    assert given.claim.end is None
    assert given.evidence == record.evidence
    assert given.evidence_digest == evidence_digest(record.evidence)
    assert given.standing == standing


def test_a_weigher_is_given_only_a_claim_the_wiki_keeps(
    wiki: WikiRepository,
) -> None:
    with pytest.raises(WikiJudgingError, match="is not kept"):
        weigh_input(wiki, UUID(int=7), MODELS, at=GIVEN)


def test_a_weight_is_any_json() -> None:
    assert WeighOutput(weight={"confidence": 0.8}).weight == {"confidence": 0.8}


# Published schemas


@pytest.mark.parametrize("role", list(WikiRole))
@pytest.mark.parametrize("side", ["input", "output"])
def test_each_contract_is_published_as_the_engine_reads_it(
    role: WikiRole,
    side: str,
) -> None:
    published = SCHEMAS / f"wiki-{role.value}-{side}.json"

    assert json.loads(published.read_text(encoding="utf-8")) == CONTRACT_SCHEMAS[role][side], (
        f"Regenerate {published.name}: python -m azathoth.wiki docs/schemas"
    )


def test_the_published_schemas_are_the_models_schemas() -> None:
    assert CONTRACT_SCHEMAS[WikiRole.JUDGE]["input"] == JudgeInput.model_json_schema(
        mode="serialization"
    )
    assert CONTRACT_SCHEMAS[WikiRole.JUDGE]["output"] == JudgeOutput.model_json_schema()
    assert CONTRACT_SCHEMAS[WikiRole.WEIGHER]["input"] == WeighInput.model_json_schema(
        mode="serialization"
    )
    assert CONTRACT_SCHEMAS[WikiRole.WEIGHER]["output"] == WeighOutput.model_json_schema()


# Fitting a role


@pytest.mark.parametrize("role", list(WikiRole))
def test_a_workflow_declaring_the_published_schemas_fits(
    role: WikiRole,
) -> None:
    assert contract_violations(role, specification(role)) == ()


@pytest.mark.parametrize("role", list(WikiRole))
def test_the_examples_are_what_the_engine_gives_and_every_answer(
    role: WikiRole,
) -> None:
    inputs, outputs = contract_examples(role)

    assert inputs and outputs

    if role == WikiRole.JUDGE:
        assert {JudgeOutput.model_validate(each).decision for each in outputs} == set(
            VerdictDecision
        )
        assert any(JudgeInput.model_validate(each).earlier for each in inputs)
        assert any(JudgeInput.model_validate(each).standing[0].claim for each in inputs)
    else:
        assert all(WeighInput.model_validate(each).evidence for each in inputs)


def test_a_workflow_declaring_no_schemas_does_not_fit() -> None:
    bare = WorkflowSpecification.model_validate(
        workflow(JUDGE_WORKFLOW_ID, tool_step(COUNT_STEP_ID, "word_count"))
    )

    assert contract_violations(WikiRole.JUDGE, bare) == (
        "it declares no input schema; a judge is given a JudgeInput",
        "it declares no output schema; a judge returns a JudgeOutput",
    )


def test_a_workflow_refusing_what_a_judge_is_given_does_not_fit() -> None:
    narrow = specification(WikiRole.JUDGE, input_schema={"type": "string"})

    [refused] = contract_violations(WikiRole.JUDGE, narrow)

    assert refused.startswith("its input schema refuses what a judge is given: ")
    assert "is not of type 'string'" in refused


def test_a_workflow_that_cannot_say_every_decision_does_not_fit() -> None:
    accepts = specification(
        WikiRole.JUDGE,
        output_schema={
            "type": "object",
            "properties": {"decision": {"const": "accept"}, "kind": {"type": "string"}},
            "required": ["decision"],
        },
    )

    [refused] = contract_violations(WikiRole.JUDGE, accepts)

    assert refused.startswith("its output schema refuses an answer a judge may give: ")
    assert "'accept' was expected" in refused


def test_the_word_count_workflow_fits_neither_role() -> None:
    counting = WorkflowSpecification.model_validate(
        workflow(JUDGE_WORKFLOW_ID, tool_step(COUNT_STEP_ID, "word_count"))
    )

    assert contract_violations(WikiRole.WEIGHER, counting)[0] == (
        "it declares no input schema; a weigher is given a WeighInput"
    )


def test_the_schemas_are_written_where_asked(
    tmp_path: Path,
) -> None:
    assert main([str(tmp_path)]) == 0
    assert sorted(path.name for path in tmp_path.iterdir()) == sorted(
        path.name for path in SCHEMAS.iterdir() if path.name.startswith("wiki-")
    )
