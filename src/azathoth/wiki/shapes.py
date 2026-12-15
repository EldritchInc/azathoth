"""The shapes the wiki keeps, checked for shape and never for meaning (ADR 0165).

The engine gives a workflow the mechanics of a wiki and judges nothing. A
claim states a value of a subject in a scope, for a lifetime. Evidence says
who gave it, which compartments it is filed in, what kind it is, what it
says, and when; its source, its compartments and its kind are names a
workflow chooses, and nothing here reads meaning into them. A submission
proposes claims on evidence, and its verdict comes from a judge workflow:
accept, reject with a reason, or insufficient evidence with what is
missing, naming the judge revision that made it.

Evidence seen again is the same evidence: what makes it the same is what
it says, from whom, where it is filed, of what kind, whether it is attested
and its label, never when it was given or recorded or which run sent it,
which its sighting counts instead (ADR 0166).
"""

import unicodedata
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Final, Self
from uuid import UUID, uuid4

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_validator,
    model_validator,
)

from azathoth.revisions import json_digest
from azathoth.sensitivity import Sensitivity, effective_sensitivity, stored_sensitivity

MAX_NAME_LENGTH: Final = 200
"""The most characters a subject's name or alias holds."""

MAX_ALIASES: Final = 50
"""The most aliases a subject has."""

MAX_SCOPE_LENGTH: Final = 200
"""The most characters a claim's scope holds."""

MAX_SOURCE_LENGTH: Final = 500
"""The most characters an evidence source holds."""

MAX_COMPARTMENT_LENGTH: Final = 200
"""The most characters a compartment's name holds."""

MAX_COMPARTMENTS: Final = 50
"""The most compartments one item of evidence is filed in."""

MAX_KIND_LENGTH: Final = 100
"""The most characters a kind of evidence holds."""

MAX_REASON_LENGTH: Final = 2_000
"""The most characters a reason, or one missing item, holds."""

TOPIC_SCOPE_PREFIX: Final = "topic:"
"""What begins a topic's own scope: `topic:` and the topic subject's id (ADR 0167)."""

MAX_ITEMS: Final = 100
"""The most claims, evidence or missing items one submission or verdict holds."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


def _text(
    value: str,
    what: str,
    max_length: int,
    *,
    empty: bool = False,
) -> str:
    """Return a text in its composed form, or raise when it is not one line of text.

    Raises:
        ValueError: The text is blank (unless `empty` allows an empty one),
            longer than `max_length`, or holds a control character.
    """

    composed = unicodedata.normalize("NFC", value)

    if not composed and empty:
        return composed

    if not composed.strip():
        raise ValueError(f"{what} must not be blank.")

    if len(composed) > max_length:
        raise ValueError(f"{what} holds at most {max_length} characters; got {len(composed)}.")

    if any(unicodedata.category(character) == "Cc" for character in composed):
        raise ValueError(f"{what} must not hold control characters.")

    return composed


def _utc(
    moment: datetime,
) -> datetime:
    """Return a time with an offset as the same moment in UTC."""

    return moment.astimezone(UTC)


# Subjects


class Subject(BaseModel):
    """What claims are about: a name, and the other names it goes by."""

    model_config = _FROZEN

    id: UUID = Field(default_factory=uuid4)
    name: str
    aliases: tuple[str, ...] = Field(default=(), max_length=MAX_ALIASES)

    @field_validator("name")
    @classmethod
    def check_name(
        cls,
        name: str,
    ) -> str:
        """Require one line of text."""

        return _text(name, "A subject's name", MAX_NAME_LENGTH)

    @field_validator("aliases")
    @classmethod
    def check_aliases(
        cls,
        aliases: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each alias to be one line of text."""

        return tuple(_text(alias, "An alias", MAX_NAME_LENGTH) for alias in aliases)

    @model_validator(mode="after")
    def check_names_once(
        self,
    ) -> Self:
        """Require each name, ignoring case, once among the name and its aliases."""

        names = [self.name, *self.aliases]
        folded = {name.casefold() for name in names}

        if len(folded) != len(names):
            raise ValueError("A subject is named once by each name, ignoring case.")

        return self


# Lifetimes


class LifetimeKind(StrEnum):
    """How long a claim should hold, kept apart from how sure anyone is of it."""

    TIMELESS = "timeless"
    DURABLE = "durable"
    SHORT_LIVED = "short_lived"


class LifetimeBasis(StrEnum):
    """Whether a claim's lifetime was stated by its source, or guessed."""

    STATED = "stated"
    GUESSED = "guessed"


class Lifetime(BaseModel):
    """How long a claim should hold.

    A timeless claim holds for good; a durable one holds until something
    replaces it, and may hint when it is worth checking again; a
    short-lived one holds until its time, and then falls away.
    """

    model_config = _FROZEN

    kind: LifetimeKind
    basis: LifetimeBasis
    recheck_after_seconds: int | None = Field(default=None, gt=0)
    until: AwareDatetime | None = None

    @field_validator("until")
    @classmethod
    def in_utc(
        cls,
        until: datetime | None,
    ) -> datetime | None:
        """Keep the end of a lifetime as the same moment in UTC."""

        return None if until is None else _utc(until)

    @model_validator(mode="after")
    def check_kind(
        self,
    ) -> Self:
        """Require exactly what the lifetime's kind holds."""

        if self.kind == LifetimeKind.SHORT_LIVED:
            if self.until is None:
                raise ValueError("A short-lived lifetime says when it ends.")

            if self.recheck_after_seconds is not None:
                raise ValueError("A short-lived lifetime ends; it is not rechecked.")

        elif self.until is not None:
            raise ValueError(f"A {self.kind.value} lifetime has no end.")

        if self.kind == LifetimeKind.TIMELESS and self.recheck_after_seconds is not None:
            raise ValueError("A timeless lifetime is not rechecked.")

        return self

    def live_at(
        self,
        moment: datetime,
    ) -> bool:
        """Return whether a claim of this lifetime still holds at a moment."""

        return self.until is None or moment < self.until


# Claims and evidence


def topic_scope(
    topic_id: UUID,
) -> str:
    """Return the scope a claim putting a subject in a topic is made in."""

    return f"{TOPIC_SCOPE_PREFIX}{topic_id}"


def topic_of(
    scope: str,
) -> UUID | None:
    """Return the topic a scope is the scope of, or None for any other scope.

    Raises:
        ValueError: The scope begins as a topic's does, but names no topic.
    """

    if not scope.startswith(TOPIC_SCOPE_PREFIX):
        return None

    try:
        return UUID(scope.removeprefix(TOPIC_SCOPE_PREFIX))
    except ValueError as exc:
        raise ValueError(f"A topic's scope names the topic's id, not {scope!r}.") from exc


class Claim(BaseModel):
    """A value of a subject, in a scope, for a lifetime, and the subject it links to, if any.

    The scope is a name a workflow chooses ("by car", "at rush hour"), or
    empty for none; claims of one subject in different scopes are different
    claims. A claim may link its subject to another, `links_to`: its scope
    says how, and its value what is said of the link. A topic is a subject
    like any other: a claim in the scope `topic:<topic id>` puts its subject
    in that topic, and links to it (ADR 0167).
    """

    model_config = _FROZEN

    subject_id: UUID
    scope: str = ""
    value: JsonValue
    lifetime: Lifetime
    links_to: UUID | None = None

    @model_validator(mode="after")
    def check_link(
        self,
    ) -> Self:
        """Require a link to another subject, and a claim in a topic's scope to link to it."""

        if self.links_to == self.subject_id:
            raise ValueError("A claim links its subject to another, never its own.")

        topic = topic_of(self.scope)

        if topic is not None and self.links_to != topic:
            raise ValueError(f"A claim in the scope of topic {topic} links to that topic.")

        return self

    @field_validator("scope")
    @classmethod
    def check_scope(
        cls,
        scope: str,
    ) -> str:
        """Require one line of text, or none."""

        return _text(scope, "A claim's scope", MAX_SCOPE_LENGTH, empty=True)

    @field_validator("value")
    @classmethod
    def check_value(
        cls,
        value: JsonValue,
    ) -> JsonValue:
        """Require a value."""

        if value is None:
            raise ValueError("A claim states a value.")

        return value


class Evidence(BaseModel):
    """One item of evidence: who gave it, where it is filed, what kind, what it says, and when.

    Its source, compartments and kind are names the submitting workflow
    chooses. A reader is shown only evidence filed in a compartment its run
    holds. `source_is_caller` says the source is whoever started the run,
    which the engine can attest; any other source is the workflow's word.
    """

    model_config = _FROZEN

    source: str
    compartments: tuple[str, ...] = Field(min_length=1, max_length=MAX_COMPARTMENTS)
    kind: str
    content: JsonValue
    given_at: AwareDatetime
    source_is_caller: bool = False

    @field_validator("source")
    @classmethod
    def check_source(
        cls,
        source: str,
    ) -> str:
        """Require one line of text."""

        return _text(source, "An evidence source", MAX_SOURCE_LENGTH)

    @field_validator("compartments")
    @classmethod
    def check_compartments(
        cls,
        compartments: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each compartment named once, kept in one order."""

        names = [_text(name, "A compartment", MAX_COMPARTMENT_LENGTH) for name in compartments]

        if len(set(names)) != len(names):
            raise ValueError("Evidence is filed in each compartment once.")

        return tuple(sorted(names))

    @field_validator("kind")
    @classmethod
    def check_kind(
        cls,
        kind: str,
    ) -> str:
        """Require one line of text."""

        return _text(kind, "A kind of evidence", MAX_KIND_LENGTH)

    @field_validator("content")
    @classmethod
    def check_content(
        cls,
        content: JsonValue,
    ) -> JsonValue:
        """Require something said."""

        if content is None:
            raise ValueError("Evidence says something.")

        return content

    @field_validator("given_at")
    @classmethod
    def in_utc(
        cls,
        given_at: datetime,
    ) -> datetime:
        """Keep the time evidence was given as the same moment in UTC."""

        return _utc(given_at)


def evidence_identity(
    evidence: Evidence,
    *,
    attested: bool = False,
    sensitivity: Sensitivity | None = None,
) -> str:
    """Return what names an item of evidence however often it is seen (ADR 0166).

    It is the digest of what the evidence says, from whom, in which
    compartments, of what kind, whether its source says it is the caller,
    whether that is attested, and its label as data keeps it, none for
    internal. When it was given is not part of it.
    """

    label = stored_sensitivity(effective_sensitivity(sensitivity))

    return json_digest(
        {
            "source": evidence.source,
            "compartments": list(evidence.compartments),
            "kind": evidence.kind,
            "content": evidence.content,
            "source_is_caller": evidence.source_is_caller,
            "attested": attested,
            "sensitivity": None if label is None else label.value,
        }
    )


class EvidenceSighting(BaseModel):
    """How often an item of evidence was seen, and when and by which run, first and last.

    A run of None is evidence recorded outside any run.
    """

    model_config = _FROZEN

    times: int = Field(ge=1)
    first_given_at: AwareDatetime
    last_given_at: AwareDatetime
    first_recorded_at: AwareDatetime
    last_recorded_at: AwareDatetime
    first_run_id: UUID | None = None
    last_run_id: UUID | None = None

    @field_validator("first_given_at", "last_given_at", "first_recorded_at", "last_recorded_at")
    @classmethod
    def in_utc(
        cls,
        moment: datetime,
    ) -> datetime:
        """Keep each time as the same moment in UTC."""

        return _utc(moment)

    @model_validator(mode="after")
    def check_order(
        self,
    ) -> Self:
        """Require the first of each before or at the last."""

        if self.first_given_at > self.last_given_at:
            raise ValueError("Evidence is first given before it is last given.")

        if self.first_recorded_at > self.last_recorded_at:
            raise ValueError("Evidence is first recorded before it is last recorded.")

        return self

    @classmethod
    def first(
        cls,
        *,
        given_at: datetime,
        recorded_at: datetime,
        run_id: UUID | None,
    ) -> "EvidenceSighting":
        """Return the sighting of evidence seen once."""

        return cls(
            times=1,
            first_given_at=given_at,
            last_given_at=given_at,
            first_recorded_at=recorded_at,
            last_recorded_at=recorded_at,
            first_run_id=run_id,
            last_run_id=run_id,
        )

    def seen_again(
        self,
        *,
        given_at: datetime,
        recorded_at: datetime,
        run_id: UUID | None,
    ) -> "EvidenceSighting":
        """Return this sighting counting one more: the earliest and latest given and recorded.

        The last run is the one that recorded it latest.
        """

        given = _utc(given_at)
        recorded = _utc(recorded_at)
        latest = recorded >= self.last_recorded_at

        return EvidenceSighting(
            times=self.times + 1,
            first_given_at=min(self.first_given_at, given),
            last_given_at=max(self.last_given_at, given),
            first_recorded_at=min(self.first_recorded_at, recorded),
            last_recorded_at=max(self.last_recorded_at, recorded),
            first_run_id=run_id if recorded < self.first_recorded_at else self.first_run_id,
            last_run_id=run_id if latest else self.last_run_id,
        )


class RecordedEvidence(BaseModel):
    """Evidence as the engine records it: named by its identity, with how often it was seen.

    The engine attests a source only when the evidence says its source is
    the caller and the run's caller is the one it recorded. `sensitivity`
    is the label of the run that recorded it, kept as data keeps labels:
    none for internal. Its `id` is its identity, so the same evidence seen
    again is recorded under the same name (ADR 0166).
    """

    model_config = _FROZEN

    id: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence: Evidence
    seen: EvidenceSighting
    attested: bool = False
    sensitivity: Sensitivity | None = None

    @model_validator(mode="before")
    @classmethod
    def named(
        cls,
        data: Any,
    ) -> Any:
        """Name evidence given no name by its identity."""

        if isinstance(data, dict) and "id" not in data and "evidence" in data:
            given = data["evidence"]
            item = given if isinstance(given, Evidence) else Evidence.model_validate(given)
            label = data.get("sensitivity")

            return {
                **data,
                "id": evidence_identity(
                    item,
                    attested=bool(data.get("attested", False)),
                    sensitivity=None if label is None else Sensitivity(label),
                ),
            }

        return data

    @model_validator(mode="after")
    def check_attested(
        self,
    ) -> Self:
        """Attest only evidence whose source says it is the caller, and require its own name."""

        if self.attested and not self.evidence.source_is_caller:
            raise ValueError("Only evidence whose source is the caller can be attested.")

        if self.id != self.identity:
            raise ValueError("Recorded evidence is named by its identity.")

        return self

    @property
    def identity(
        self,
    ) -> str:
        """Return what names this evidence however often it is seen."""

        return evidence_identity(
            self.evidence, attested=self.attested, sensitivity=self.sensitivity
        )

    @classmethod
    def first(
        cls,
        evidence: Evidence,
        *,
        recorded_at: datetime,
        run_id: UUID | None = None,
        attested: bool = False,
        sensitivity: Sensitivity | None = None,
    ) -> "RecordedEvidence":
        """Return evidence recorded for the first time."""

        return cls.model_validate(
            {
                "evidence": evidence,
                "seen": EvidenceSighting.first(
                    given_at=evidence.given_at, recorded_at=recorded_at, run_id=run_id
                ),
                "attested": attested,
                "sensitivity": sensitivity,
            }
        )


# Submissions


class SubmissionKind(StrEnum):
    """What a submission does to the claims standing on its subjects and scopes.

    A new fact stands where no claim does; a correction replaces the claim
    standing, which is kept; an overlay covers it while it lives, and falls
    away when it ends, leaving it as it was.
    """

    NEW_FACT = "new_fact"
    CORRECTION = "correction"
    OVERLAY = "overlay"


class Submission(BaseModel):
    """Claims proposed on evidence, of a kind, or with the kind left to the judge.

    A claim names a subject the wiki keeps, or one the submission introduces
    in `subjects`; an introduced subject is kept once its submission is
    accepted.
    """

    model_config = _FROZEN

    subjects: tuple[Subject, ...] = Field(default=(), max_length=MAX_ITEMS)
    claims: tuple[Claim, ...] = Field(min_length=1, max_length=MAX_ITEMS)
    evidence: tuple[Evidence, ...] = Field(min_length=1, max_length=MAX_ITEMS)
    kind: SubmissionKind | None = None

    @model_validator(mode="after")
    def check_claims(
        self,
    ) -> Self:
        """Require subjects introduced once, a claim per subject and scope, and overlays to end."""

        if len({subject.id for subject in self.subjects}) != len(self.subjects):
            raise ValueError("A submission introduces each subject once.")

        places = [(claim.subject_id, claim.scope) for claim in self.claims]

        if len(set(places)) != len(places):
            raise ValueError("A submission proposes one claim per subject and scope.")

        identities = {evidence_identity(item) for item in self.evidence}

        if len(identities) != len(self.evidence):
            raise ValueError("A submission gives each item of evidence once.")

        if self.kind == SubmissionKind.OVERLAY and any(
            claim.lifetime.kind != LifetimeKind.SHORT_LIVED for claim in self.claims
        ):
            raise ValueError("An overlay's claims are short-lived.")

        return self


# Verdicts and receipts


class VerdictDecision(StrEnum):
    """What a judge decided of a submission."""

    ACCEPT = "accept"
    REJECT = "reject"
    INSUFFICIENT = "insufficient"


class WorkflowRevision(BaseModel):
    """One revision of a workflow: the judge that made a verdict, or the weigher of a claim."""

    model_config = _FROZEN

    workflow_id: UUID
    revision: int = Field(ge=1)


JudgeRevision = WorkflowRevision
"""The revision of the judge workflow that made a verdict."""


class Verdict(BaseModel):
    """A judge's decision of a submission, and what it rests on.

    An acceptance names the kind it accepts; a rejection says why; a
    submission short of evidence is told what is missing. `rests_on` names
    the claims the judgement depended on.
    """

    model_config = _FROZEN

    decision: VerdictDecision
    kind: SubmissionKind | None = None
    reason: str = ""
    missing: tuple[str, ...] = Field(default=(), max_length=MAX_ITEMS)
    judge: JudgeRevision
    rests_on: tuple[UUID, ...] = Field(default=(), max_length=MAX_ITEMS)

    @field_validator("reason")
    @classmethod
    def check_reason(
        cls,
        reason: str,
    ) -> str:
        """Require a reason to be empty or text."""

        return _text(reason, "A verdict's reason", MAX_REASON_LENGTH, empty=True)

    @field_validator("missing")
    @classmethod
    def check_missing(
        cls,
        missing: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each missing item to be text."""

        return tuple(_text(item, "A missing item", MAX_REASON_LENGTH) for item in missing)

    @field_validator("rests_on")
    @classmethod
    def check_rests_on(
        cls,
        rests_on: tuple[UUID, ...],
    ) -> tuple[UUID, ...]:
        """Require each claim rested on once."""

        if len(set(rests_on)) != len(rests_on):
            raise ValueError("A verdict rests on each claim once.")

        return rests_on

    @model_validator(mode="after")
    def check_decision(
        self,
    ) -> Self:
        """Require what the decision needs, and missing items only when evidence is short."""

        if self.decision == VerdictDecision.ACCEPT and self.kind is None:
            raise ValueError("An acceptance names the kind it accepts.")

        if self.decision == VerdictDecision.REJECT and not self.reason:
            raise ValueError("A rejection says why.")

        if self.decision == VerdictDecision.INSUFFICIENT and not self.missing:
            raise ValueError("A submission short of evidence is told what is missing.")

        if self.decision != VerdictDecision.INSUFFICIENT and self.missing:
            raise ValueError("Only a submission short of evidence is told what is missing.")

        return self


class ReceiptState(StrEnum):
    """Where a submission stands."""

    WAITING = "waiting"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    INSUFFICIENT = "insufficient"


_STATES: Final[dict[VerdictDecision, ReceiptState]] = {
    VerdictDecision.ACCEPT: ReceiptState.ACCEPTED,
    VerdictDecision.REJECT: ReceiptState.REJECTED,
    VerdictDecision.INSUFFICIENT: ReceiptState.INSUFFICIENT,
}
"""The state a receipt is in once its submission is decided."""


class Receipt(BaseModel):
    """Where a submission stands: waiting, or decided with its verdict.

    A reader who may not see everything its judge was given is shown the
    decision, in its state, and when it was made, with the verdict withheld
    (ADR 0169).
    """

    model_config = _FROZEN

    submission_id: UUID
    state: ReceiptState
    submitted_at: AwareDatetime
    verdict: Verdict | None = None
    decided_at: AwareDatetime | None = None
    withheld: bool = Field(
        default=False,
        description="Whether its verdict is withheld from this reader, who sees the decision.",
    )

    @model_validator(mode="after")
    def check_state(
        self,
    ) -> Self:
        """Require a verdict and its time exactly when decided, in the verdict's state.

        A withheld verdict is not carried, though its time is.
        """

        if self.state == ReceiptState.WAITING:
            if self.verdict is not None or self.decided_at is not None or self.withheld:
                raise ValueError("A waiting receipt has no verdict.")

            return self

        if self.decided_at is None:
            raise ValueError("A decided receipt carries when it was decided.")

        if self.decided_at < self.submitted_at:
            raise ValueError("A submission is decided after it was submitted.")

        if self.withheld:
            if self.verdict is not None:
                raise ValueError("A receipt whose verdict is withheld does not carry it.")

            return self

        if self.verdict is None:
            raise ValueError("A decided receipt carries its verdict and when it was decided.")

        if _STATES[self.verdict.decision] != self.state:
            raise ValueError(f"A receipt {self.state.value} carries a verdict of that decision.")

        return self

    def without_verdict(
        self,
    ) -> "Receipt":
        """Return this receipt with its verdict withheld: its decision and when, no more."""

        if self.state == ReceiptState.WAITING:
            return self

        return self.model_copy(update={"verdict": None, "withheld": True})

    @classmethod
    def waiting(
        cls,
        submission_id: UUID,
        submitted_at: datetime,
    ) -> "Receipt":
        """Return the receipt of a submission not yet decided."""

        return cls(
            submission_id=submission_id,
            state=ReceiptState.WAITING,
            submitted_at=submitted_at,
        )

    @classmethod
    def decided(
        cls,
        receipt: "Receipt",
        verdict: Verdict,
        decided_at: datetime,
    ) -> "Receipt":
        """Return a receipt as its verdict decided it."""

        return cls(
            submission_id=receipt.submission_id,
            state=_STATES[verdict.decision],
            submitted_at=receipt.submitted_at,
            verdict=verdict,
            decided_at=decided_at,
        )


def submission_identity(
    submission: Submission,
    evidence: tuple[RecordedEvidence, ...],
    *,
    root_run_id: UUID | None,
) -> str:
    """Return what names a submission however often it is made (ADR 0166).

    It is the digest of where it is written, the wiki, or the tree whose
    root run is `root_run_id`, the subjects it introduces, the claims it
    proposes, its kind, and its evidence by identity, each in an order of
    its own, so the same submission given in another order is the same.
    """

    subjects: list[JsonValue] = [
        subject.model_dump(mode="json")
        for subject in sorted(submission.subjects, key=lambda subject: str(subject.id))
    ]
    claims: list[JsonValue] = [
        claim.model_dump(mode="json", exclude_none=True)
        for claim in sorted(
            submission.claims, key=lambda claim: (str(claim.subject_id), claim.scope)
        )
    ]
    identities: list[JsonValue] = [identity for identity in sorted(item.id for item in evidence)]

    return json_digest(
        {
            "written_to": None if root_run_id is None else str(root_run_id),
            "subjects": subjects,
            "claims": claims,
            "kind": None if submission.kind is None else submission.kind.value,
            "evidence": identities,
        }
    )


def shape_digest(
    shape: BaseModel,
) -> str:
    """Return the sha256 hex digest of a shape's canonical JSON, without what it leaves unset."""

    return json_digest(shape.model_dump(mode="json", exclude_none=True))


__all__ = [
    "MAX_ALIASES",
    "MAX_COMPARTMENTS",
    "MAX_COMPARTMENT_LENGTH",
    "MAX_ITEMS",
    "MAX_KIND_LENGTH",
    "MAX_NAME_LENGTH",
    "MAX_REASON_LENGTH",
    "MAX_SCOPE_LENGTH",
    "MAX_SOURCE_LENGTH",
    "TOPIC_SCOPE_PREFIX",
    "Claim",
    "Evidence",
    "EvidenceSighting",
    "JudgeRevision",
    "Lifetime",
    "LifetimeBasis",
    "LifetimeKind",
    "Receipt",
    "ReceiptState",
    "RecordedEvidence",
    "Subject",
    "Submission",
    "SubmissionKind",
    "Verdict",
    "VerdictDecision",
    "WorkflowRevision",
    "evidence_identity",
    "shape_digest",
    "submission_identity",
    "topic_of",
    "topic_scope",
]
