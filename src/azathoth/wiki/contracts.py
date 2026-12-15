"""What the wiki's judge and weigher are given and must return (ADR 0169).

A judge is given its role's models, the submission with its evidence as
recorded and counted, what stands in each subject and scope it claims, the
earlier submissions of its subjects that were rejected or found
insufficient, and, for a submission made again to be judged again, the
verdict that broke and the end of the claim that broke it. It returns a
`JudgeOutput`, which becomes a verdict naming the judge revision that ran.
A weigher is given its role's models, a claim and its end, the evidence it
stands on with the digest a weight is kept under, and what stands in its
scope; it returns a `WeighOutput`.

The schemas of each are published under `docs/schemas` and regenerated
with `python -m azathoth.wiki docs/schemas`. A workflow fits a
role when it declares an input and an output schema, its input schema
takes every example input the engine builds, and its output schema allows
every example answer. Fitting is checked when a workflow is named to a
role; what a run returns is checked again when it runs.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Final
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from azathoth.wiki.judging import WikiJudging, WikiJudgingError, evidence_digest
from azathoth.wiki.roles import MAX_ROLE_MODELS, WikiRole, WikiWorkflowSetting
from azathoth.wiki.shapes import (
    MAX_ITEMS,
    Claim,
    Evidence,
    JudgeRevision,
    Lifetime,
    LifetimeBasis,
    LifetimeKind,
    RecordedEvidence,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
)
from azathoth.wiki.storage import (
    ClaimHistory,
    InMemoryWikiRepository,
    Rejudging,
    Standing,
    SubmissionRecord,
    VerdictRecord,
    WikiRepository,
)

if TYPE_CHECKING:
    from azathoth.workflows import WorkflowSpecification

_CONTRACT: Final = ConfigDict(frozen=True, extra="forbid")

_REFUSED: Final = frozenset({VerdictDecision.REJECT, VerdictDecision.INSUFFICIENT})
"""The decisions a judge is shown again as earlier submissions."""


class RoleModels(BaseModel):
    """The models a role's runs may use: at least one judge model and one decision model."""

    model_config = _CONTRACT

    judge_models: tuple[str, ...] = Field(min_length=1, max_length=MAX_ROLE_MODELS)
    decision_models: tuple[str, ...] = Field(min_length=1, max_length=MAX_ROLE_MODELS)

    @classmethod
    def of(
        cls,
        setting: WikiWorkflowSetting,
    ) -> "RoleModels":
        """Return the models a naming of a role gives its runs."""

        return cls(judge_models=setting.judge_models, decision_models=setting.decision_models)


class EarlierSubmission(BaseModel):
    """A submission of the same subjects that was rejected or found insufficient, and why."""

    model_config = _CONTRACT

    submission: SubmissionRecord
    verdict: VerdictRecord


class JudgeInput(BaseModel):
    """What a judge is given: the submission, what stands, and earlier refusals of its subjects."""

    model_config = _CONTRACT

    models: RoleModels
    submission: SubmissionRecord
    standing: tuple[Standing, ...] = Field(
        description="What stands in each subject and scope the submission claims, in its order.",
    )
    earlier: tuple[EarlierSubmission, ...] = Field(
        description="Earlier submissions of its subjects rejected or found insufficient, oldest "
        "first.",
    )
    rejudges: Rejudging | None = Field(
        default=None,
        description="For a submission made again to be judged again, the verdict that broke and "
        "the end of the claim that broke it; otherwise None.",
    )


class JudgeOutput(BaseModel):
    """What a judge returns: its decision, and what the decision needs."""

    model_config = _CONTRACT

    decision: VerdictDecision
    kind: SubmissionKind | None = None
    reason: str = ""
    missing: tuple[str, ...] = Field(default=(), max_length=MAX_ITEMS)
    rests_on: tuple[UUID, ...] = Field(default=(), max_length=MAX_ITEMS)

    def verdict(
        self,
        judge: JudgeRevision,
    ) -> Verdict:
        """Return the verdict this answer is, made by a judge revision.

        Raises:
            ValidationError: The answer is no verdict: an acceptance names no
                kind, a rejection no reason, or a shortfall nothing missing.
        """

        return Verdict(
            decision=self.decision,
            kind=self.kind,
            reason=self.reason,
            missing=self.missing,
            judge=judge,
            rests_on=self.rests_on,
        )


class WeighInput(BaseModel):
    """What a weigher is given: a claim, the evidence it stands on, and what stands in its scope."""

    model_config = _CONTRACT

    models: RoleModels
    claim: ClaimHistory
    evidence: tuple[RecordedEvidence, ...]
    evidence_digest: str = Field(
        pattern=r"^[0-9a-f]{64}$",
        description="The digest of the claim's evidence a weight is kept under.",
    )
    standing: Standing


class WeighOutput(BaseModel):
    """What a weigher returns: a weight, whatever it says."""

    model_config = _CONTRACT

    weight: JsonValue


def _oldest(
    earlier: EarlierSubmission,
) -> tuple[datetime, str]:
    """Order earlier submissions oldest first."""

    return earlier.submission.submitted_at, str(earlier.submission.id)


def judge_input(
    wiki: WikiRepository,
    submission_id: UUID,
    models: RoleModels,
    *,
    at: datetime,
) -> JudgeInput:
    """Return what a judge is given of a submission at a moment.

    The judge reads every compartment: what stands is what stands for every
    reader, and its reasons are shown to a reader only as far as that reader
    may see what it was given.

    Raises:
        WikiJudgingError: The submission is not in the wiki.
    """

    record = wiki.submission(submission_id)

    if record is None:
        raise WikiJudgingError(
            f"Submission {submission_id} is not in the wiki; a tree's own memory is never judged."
        )

    standing, earlier = _gathered(wiki, record, at)

    return JudgeInput(
        models=models,
        submission=record,
        standing=standing,
        earlier=earlier,
        rejudges=wiki.rejudging(record.id),
    )


def _gathered(
    wiki: WikiRepository,
    record: SubmissionRecord,
    at: datetime,
) -> tuple[tuple[Standing, ...], tuple[EarlierSubmission, ...]]:
    """Return what stood in each subject and scope a submission claims at a moment.

    Return too the earlier submissions of its subjects refused by then,
    oldest first.
    """

    scopes = dict.fromkeys((claim.subject_id, claim.scope) for claim in record.submission.claims)
    earlier: dict[UUID, EarlierSubmission] = {}

    for subject_id in record.subject_ids:
        for other in wiki.submissions(subject_id):
            decided = wiki.verdict(other.id)

            if (
                other.id != record.id
                and decided is not None
                and decided.decided_at <= at
                and decided.verdict.decision in _REFUSED
            ):
                earlier.setdefault(other.id, EarlierSubmission(submission=other, verdict=decided))

    return (
        tuple(wiki.standing(subject, scope, at) for subject, scope in scopes),
        tuple(sorted(earlier.values(), key=_oldest)),
    )


def given_records(
    wiki: WikiRepository,
    record: SubmissionRecord,
    standing: tuple[Standing, ...],
    earlier: tuple[EarlierSubmission, ...],
) -> tuple[SubmissionRecord, ...]:
    """Return every submission whose evidence a judge is given, each once.

    They are the submission itself, those that made what stands, and the
    earlier ones refused.
    """

    given: dict[UUID, SubmissionRecord] = {record.id: record}

    for stood in standing:
        for claim in (stood.base, stood.overlay):
            if claim is not None and claim.submission_id not in given:
                made = wiki.submission(claim.submission_id)

                if made is not None:
                    given[made.id] = made

    for refused in earlier:
        given.setdefault(refused.submission.id, refused.submission)

    return tuple(given.values())


def records_given(
    wiki: WikiRepository,
    record: SubmissionRecord,
    *,
    at: datetime,
) -> tuple[SubmissionRecord, ...]:
    """Return every submission whose evidence a judge of one is given at a moment."""

    return given_records(wiki, record, *_gathered(wiki, record, at))


def judged_records(
    wiki: WikiRepository,
    submission_id: UUID,
) -> tuple[SubmissionRecord, ...]:
    """Return every submission whose evidence its judge was given when it decided one.

    What the judge was given is worked out again as it stood just before the
    verdict, since the wiki keeps every claim and verdict with its time. An
    undecided submission's judge was given nothing yet.
    """

    record = wiki.submission(submission_id)
    decided = wiki.verdict(submission_id)

    if record is None or decided is None:
        return ()

    return records_given(wiki, record, at=decided.decided_at - timedelta(microseconds=1))


def weigh_input(
    wiki: WikiRepository,
    claim_id: UUID,
    models: RoleModels,
    *,
    at: datetime,
) -> WeighInput:
    """Return what a weigher is given of a claim at a moment.

    Raises:
        WikiJudgingError: The claim is not kept.
    """

    entry = wiki.claim(claim_id)

    if entry is None:
        raise WikiJudgingError(f"Claim {claim_id} is not kept.")

    evidence = WikiJudging(wiki).claim_evidence(claim_id)

    return WeighInput(
        models=models,
        claim=entry,
        evidence=evidence,
        evidence_digest=evidence_digest(evidence),
        standing=wiki.standing(entry.record.claim.subject_id, entry.record.claim.scope, at),
    )


CONTRACT_SCHEMAS: Final[dict[WikiRole, dict[str, JsonValue]]] = {
    WikiRole.JUDGE: {
        "input": JudgeInput.model_json_schema(mode="serialization"),
        "output": JudgeOutput.model_json_schema(),
    },
    WikiRole.WEIGHER: {
        "input": WeighInput.model_json_schema(mode="serialization"),
        "output": WeighOutput.model_json_schema(),
    },
}
"""The published schema of what each role is given, `input`, and returns, `output`."""

_GIVEN: Final = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

_MODELS: Final = RoleModels(
    judge_models=("provider/language-model",), decision_models=("provider/decision-model",)
)

_JUDGE: Final = JudgeRevision(workflow_id=UUID(int=1), revision=1)

_ROUTE: Final = Subject(id=UUID(int=2), name="The way home")


def _submitted(
    wiki: WikiRepository,
    said: str,
    *,
    hours: int,
    scopes: tuple[str, ...] = ("",),
    kind: SubmissionKind | None = None,
    introduces: bool = False,
) -> SubmissionRecord:
    """Keep a submission of the example subject, saying something in each scope."""

    at = _GIVEN + timedelta(hours=hours)
    lifetime = Lifetime(kind=LifetimeKind.DURABLE, basis=LifetimeBasis.GUESSED)
    submission = Submission(
        subjects=(_ROUTE,) if introduces else (),
        claims=tuple(
            Claim(subject_id=_ROUTE.id, scope=scope, value={"said": said}, lifetime=lifetime)
            for scope in scopes
        ),
        evidence=(
            Evidence(
                source="source",
                compartments=("everyone",),
                kind="document",
                content={"said": said},
                given_at=at,
            ),
        ),
        kind=kind,
    )

    return wiki.record_submission(
        SubmissionRecord(
            submission=submission,
            evidence=tuple(
                RecordedEvidence.first(item, recorded_at=at) for item in submission.evidence
            ),
            submitted_at=at,
        )
    )


def _example_wiki() -> tuple[WikiRepository, SubmissionRecord, SubmissionRecord]:
    """Return a wiki with a claim standing, one rejection and one shortfall kept.

    Return it with the first submission, which introduced the subject, and
    a correction waiting to be judged.
    """

    wiki = InMemoryWikiRepository()
    judging = WikiJudging(wiki)
    first = _submitted(wiki, "Take Neptune Ave.", hours=0, introduces=True)
    judging.record_verdict(
        first.id,
        Verdict(decision=VerdictDecision.ACCEPT, kind=SubmissionKind.NEW_FACT, judge=_JUDGE),
        judge=_JUDGE,
        now=_GIVEN,
    )
    rejected = _submitted(wiki, "Take the boardwalk.", hours=1)
    judging.record_verdict(
        rejected.id,
        Verdict(
            decision=VerdictDecision.REJECT,
            reason="No cars on the boardwalk.",
            judge=_JUDGE,
            rests_on=(wiki.history(_ROUTE.id)[0].record.id,),
        ),
        judge=_JUDGE,
        now=_GIVEN + timedelta(hours=1),
    )
    short = _submitted(wiki, "Take Surf Ave.", hours=2)
    judging.record_verdict(
        short.id,
        Verdict(decision=VerdictDecision.INSUFFICIENT, missing=("A second source.",), judge=_JUDGE),
        judge=_JUDGE,
        now=_GIVEN + timedelta(hours=2),
    )
    waiting = _submitted(
        wiki,
        "Neptune Ave is closed; take Surf Ave.",
        hours=3,
        scopes=("", "winter"),
        kind=SubmissionKind.CORRECTION,
    )

    return wiki, first, waiting


def contract_examples(
    role: WikiRole,
) -> tuple[tuple[JsonValue, ...], tuple[JsonValue, ...]]:
    """Return inputs the engine builds for a role, and every kind of answer, as JSON."""

    wiki, first, waiting = _example_wiki()
    at = _GIVEN + timedelta(hours=4)

    inputs: tuple[BaseModel, ...]

    if role == WikiRole.JUDGE:
        given = (
            judge_input(wiki, first.id, _MODELS, at=_GIVEN),
            judge_input(wiki, waiting.id, _MODELS, at=at),
        )
        claim_id = wiki.history(_ROUTE.id)[0].record.id
        inputs = (*given, _rejudged(wiki, at))
        outputs: tuple[BaseModel, ...] = (
            JudgeOutput(decision=VerdictDecision.ACCEPT, kind=SubmissionKind.NEW_FACT),
            JudgeOutput(
                decision=VerdictDecision.ACCEPT,
                kind=SubmissionKind.CORRECTION,
                reason="Two sources say it is closed.",
                rests_on=(claim_id,),
            ),
            JudgeOutput(decision=VerdictDecision.REJECT, reason="A rumour."),
            JudgeOutput(decision=VerdictDecision.INSUFFICIENT, missing=("A second source.",)),
        )
    else:
        claim_id = wiki.history(_ROUTE.id)[0].record.id
        inputs = (weigh_input(wiki, claim_id, _MODELS, at=at),)
        outputs = (
            WeighOutput(weight={"confidence": 0.8}),
            WeighOutput(weight=0.8),
            WeighOutput(weight=None),
        )

    return (
        tuple(each.model_dump(mode="json") for each in inputs),
        tuple(each.model_dump(mode="json") for each in outputs),
    )


def _rejudged(
    wiki: WikiRepository,
    at: datetime,
) -> JudgeInput:
    """Accept a correction, and return what the judge of the refusal it breaks is given.

    The refusal rested on the claim the correction supersedes.
    """

    judging = WikiJudging(wiki)
    correction = _submitted(wiki, "Neptune Ave is closed.", hours=4, kind=SubmissionKind.CORRECTION)
    judging.record_verdict(
        correction.id,
        Verdict(decision=VerdictDecision.ACCEPT, kind=SubmissionKind.CORRECTION, judge=_JUDGE),
        judge=_JUDGE,
        now=at,
    )
    (again,) = judging.queue_rejudging(at + timedelta(hours=1))

    return judge_input(wiki, again.submission_id, _MODELS, at=at + timedelta(hours=1))


_GIVEN_AS: Final = {WikiRole.JUDGE: "JudgeInput", WikiRole.WEIGHER: "WeighInput"}

_RETURNS: Final = {WikiRole.JUDGE: "JudgeOutput", WikiRole.WEIGHER: "WeighOutput"}


def contract_violations(
    role: WikiRole,
    specification: "WorkflowSpecification",
) -> tuple[str, ...]:
    """Return why a workflow does not fit a role: nothing when it fits.

    It fits when it declares an input and an output schema, its input
    schema takes every input the engine gives in `contract_examples`, and
    its output schema allows every answer there. The first violation of
    each schema is said.
    """

    from azathoth.evaluation import json_schema_validator, json_schema_violations

    inputs, outputs = contract_examples(role)
    found: list[str] = []
    named = role.value
    sides = (
        (
            "input",
            specification.input_schema,
            inputs,
            f"a {named} is given a {_GIVEN_AS[role]}",
            f"refuses what a {named} is given",
        ),
        (
            "output",
            specification.output_schema,
            outputs,
            f"a {named} returns a {_RETURNS[role]}",
            f"refuses an answer a {named} may give",
        ),
    )

    for side, schema, examples, expected, refuses in sides:
        if schema is None:
            found.append(f"it declares no {side} schema; {expected}")

            continue

        validator = json_schema_validator(schema)

        for example in examples:
            violations = json_schema_violations(validator, example)

            if violations:
                first = violations[0]
                found.append(f"its {side} schema {refuses}: {first.path}: {first.message}")

                break

    return tuple(found)


def write_schemas(
    directory: Path,
) -> tuple[Path, ...]:
    """Write each role's published schemas into a directory; return the files written."""

    directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for role, schemas in CONTRACT_SCHEMAS.items():
        for side, schema in schemas.items():
            path = directory / f"wiki-{role.value}-{side}.json"
            path.write_text(json.dumps(schema, indent=2) + "\n", encoding="utf-8")
            written.append(path)

    return tuple(written)


__all__ = [
    "CONTRACT_SCHEMAS",
    "EarlierSubmission",
    "JudgeInput",
    "JudgeOutput",
    "RoleModels",
    "WeighInput",
    "WeighOutput",
    "contract_examples",
    "contract_violations",
    "given_records",
    "judge_input",
    "judged_records",
    "records_given",
    "weigh_input",
    "write_schemas",
]
