"""Where the wiki keeps what it was given and what was decided, changing and removing none of it.

Every submission is kept, with its evidence as recorded, decided or not;
every verdict is kept beside it. An accepted claim is kept as it was
accepted. When a claim stops standing, that is kept too, as its end: it was
superseded by a correction, retired with a reason, or it expired. Nothing is
updated in place and nothing is deleted (ADR 0165).

What stands for a subject and scope at a moment is worked out from that
history: the latest accepted claim that has not ended and whose lifetime
still holds, with a live overlay standing in its place while it lasts.

Each item of evidence is kept once where it was submitted, the wiki or one
tree's own memory, however often it is given: a submission keeps which
items it gave and when each was given to it. How often an item was seen,
and when and by which run first and last, is the one thing updated in place
(ADR 0166).
"""

import json
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol, Self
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

from azathoth.persistence import (
    Database,
    IntegrityError,
    Row,
    Session,
    SQLiteDatabase,
    Table,
    require_integer,
    require_text,
)
from azathoth.wiki.shapes import (
    MAX_REASON_LENGTH,
    Claim,
    EvidenceSighting,
    LifetimeKind,
    Receipt,
    RecordedEvidence,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WorkflowRevision,
    shape_digest,
    submission_identity,
)

MAX_SUBMISSION_KEY_LENGTH: Final = 255
"""The most characters the key a submission is written once under holds."""

WIKI_ROOT: Final = ""
"""Where the wiki's own evidence is kept, as `wiki_evidence` names it beside each tree's root."""

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")

WIKI_TABLES: Final = (
    Table(
        name="wiki_subjects",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_subjects (
                    id TEXT NOT NULL PRIMARY KEY,
                    name TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_submissions",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_submissions (
                    id TEXT NOT NULL PRIMARY KEY,
                    identity TEXT NOT NULL,
                    run_id TEXT,
                    submitted_at TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                wiki_submissions_by_identity
            ON
                wiki_submissions (identity)
            """,
        ),
    ),
    Table(
        name="wiki_submission_subjects",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_submission_subjects (
                    submission_id TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    PRIMARY KEY (submission_id, subject_id)
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                wiki_submission_subjects_by_subject
            ON
                wiki_submission_subjects (subject_id)
            """,
        ),
    ),
    Table(
        name="wiki_verdicts",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_verdicts (
                    submission_id TEXT NOT NULL PRIMARY KEY,
                    run_id TEXT,
                    decided_at TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_claims",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_claims (
                    id TEXT NOT NULL PRIMARY KEY,
                    submission_id TEXT NOT NULL,
                    subject_id TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    accepted_at TEXT NOT NULL,
                    ends_at TEXT,
                    links_to TEXT,
                    document TEXT NOT NULL
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                wiki_claims_by_subject
            ON
                wiki_claims (subject_id)
            """,
            """
            CREATE INDEX IF NOT EXISTS
                wiki_claims_by_link
            ON
                wiki_claims (links_to)
            """,
        ),
    ),
    Table(
        name="wiki_claim_ends",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_claim_ends (
                    claim_id TEXT NOT NULL PRIMARY KEY,
                    kind TEXT NOT NULL,
                    ended_at TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_claim_weights",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_claim_weights (
                    claim_id TEXT NOT NULL,
                    evidence_digest TEXT NOT NULL,
                    workflow_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    view TEXT NOT NULL,
                    seen INTEGER NOT NULL,
                    weighed_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (claim_id, evidence_digest, workflow_id, revision, view, seen)
                )
            """,
        ),
    ),
    Table(
        name="wiki_grants",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_grants (
                    principal TEXT NOT NULL,
                    compartment TEXT NOT NULL,
                    granted_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (principal, compartment)
                )
            """,
        ),
    ),
    Table(
        name="wiki_evidence",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_evidence (
                    root_run_id TEXT NOT NULL,
                    id TEXT NOT NULL,
                    document TEXT NOT NULL,
                    sighting TEXT NOT NULL,
                    PRIMARY KEY (root_run_id, id)
                )
            """,
        ),
    ),
    Table(
        name="wiki_submission_keys",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_submission_keys (
                    submission_key TEXT NOT NULL PRIMARY KEY,
                    root_run_id TEXT NOT NULL,
                    submission_id TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_run_memory",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_run_memory (
                    id TEXT NOT NULL PRIMARY KEY,
                    root_run_id TEXT NOT NULL,
                    identity TEXT NOT NULL,
                    submitted_at TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                wiki_run_memory_by_root
            ON
                wiki_run_memory (root_run_id, identity)
            """,
        ),
    ),
    Table(
        name="wiki_workflows",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_workflows (
                    role TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    set_at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (role, position)
                )
            """,
        ),
    ),
    Table(
        name="wiki_judging_attempts",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_judging_attempts (
                    submission_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (submission_id, position)
                )
            """,
        ),
    ),
    Table(
        name="wiki_weighing_attempts",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_weighing_attempts (
                    claim_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    at TEXT NOT NULL,
                    document TEXT NOT NULL,
                    PRIMARY KEY (claim_id, position)
                )
            """,
        ),
    ),
    Table(
        name="wiki_rejudgings",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_rejudgings (
                    submission_id TEXT NOT NULL PRIMARY KEY,
                    rejudges TEXT NOT NULL UNIQUE,
                    at TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_revision",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_revision (
                    id INTEGER NOT NULL PRIMARY KEY,
                    revision INTEGER NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_embedding_settings",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_embedding_settings (
                    position INTEGER NOT NULL PRIMARY KEY,
                    set_at TEXT NOT NULL,
                    document TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="wiki_embeddings",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                wiki_embeddings (
                    model TEXT NOT NULL,
                    digest TEXT NOT NULL,
                    vector TEXT NOT NULL,
                    PRIMARY KEY (model, digest)
                )
            """,
        ),
    ),
)
"""The wiki's tables, first declared in schema version 11, so nothing is backfilled.

`wiki_run_memory` is not the wiki: it holds what a tree not started for
production submitted, read only by that tree (ADR 0165). `wiki_evidence`
holds each item of evidence once, the wiki's under `WIKI_ROOT` and each
tree's under its root run, with how often it was seen, and
`wiki_submission_keys` the submission each step attempt's key answers with,
the same submission made again being kept once (ADR 0166). `wiki_workflows`
keeps every naming of the wiki's judge and weigher, and the models each may
use, in the order they were made, `wiki_judging_attempts` every judge run
that came to no verdict, `wiki_weighing_attempts` every weigher run that
came to no weight, and `wiki_rejudgings` every submission made again to be
judged again, with the verdict that broke and the end that broke it, each
submission judged again once (ADR 0169). `wiki_revision` holds one row, the
wiki's revision, raised by every write that changes what a reading returns,
`wiki_embedding_settings` every naming of the embedding model recall uses,
and `wiki_embeddings` each text's vector once per model (ADR 0170).
"""


class WikiConflictError(Exception):
    """A write would change or contradict what the wiki already keeps."""


def _utc(
    moment: datetime,
) -> datetime:
    """Return a time with an offset as the same moment in UTC."""

    return moment.astimezone(UTC)


# Records


class Resubmission(BaseModel):
    """How often a submission was made, when more than once, and when and by which run last."""

    model_config = _FROZEN

    times: int = Field(ge=2)
    last_submitted_at: AwareDatetime
    last_run_id: UUID | None = None

    @field_validator("last_submitted_at")
    @classmethod
    def in_utc(
        cls,
        last_submitted_at: datetime,
    ) -> datetime:
        """Keep when it was last made as the same moment in UTC."""

        return _utc(last_submitted_at)


class SubmissionRecord(BaseModel):
    """A submission as the wiki keeps it: its evidence as recorded, when, by which run.

    A submission written under a key is written once: one written again
    under the same key is the one already kept (ADR 0105). The same
    submission made again is kept once, `resubmitted` counting it, and its
    `submitted_at`, `run_id` and `key` are those it was first made with
    (ADR 0166).
    """

    model_config = _FROZEN

    id: UUID = Field(default_factory=uuid4)
    submission: Submission
    evidence: tuple[RecordedEvidence, ...]
    submitted_at: AwareDatetime
    run_id: UUID | None = None
    key: str | None = Field(default=None, min_length=1, max_length=MAX_SUBMISSION_KEY_LENGTH)
    resubmitted: Resubmission | None = None

    @field_validator("submitted_at")
    @classmethod
    def in_utc(
        cls,
        submitted_at: datetime,
    ) -> datetime:
        """Keep when it was submitted as the same moment in UTC."""

        return _utc(submitted_at)

    @model_validator(mode="after")
    def check_evidence(
        self,
    ) -> Self:
        """Require the submission's evidence, in order, each recorded once."""

        if tuple(recorded.evidence for recorded in self.evidence) != self.submission.evidence:
            raise ValueError("A submission's record holds its evidence as recorded, in order.")

        if len({recorded.id for recorded in self.evidence}) != len(self.evidence):
            raise ValueError("Each item of evidence is recorded once.")

        return self

    @property
    def subject_ids(
        self,
    ) -> tuple[UUID, ...]:
        """Return each subject the submission names, once: those it claims of, then introduces."""

        return tuple(
            dict.fromkeys(
                [
                    *(claim.subject_id for claim in self.submission.claims),
                    *(subject.id for subject in self.submission.subjects),
                ]
            )
        )

    @property
    def times_submitted(
        self,
    ) -> int:
        """Return how often the submission was made."""

        return 1 if self.resubmitted is None else self.resubmitted.times

    @property
    def last_submitted_at(
        self,
    ) -> datetime:
        """Return when the submission was last made."""

        return self.submitted_at if self.resubmitted is None else self.resubmitted.last_submitted_at

    def again(
        self,
        record: "SubmissionRecord",
    ) -> "SubmissionRecord":
        """Return this submission counting the same one made again as another record."""

        latest = record.submitted_at >= self.last_submitted_at
        last_run = (
            (self.run_id if self.resubmitted is None else self.resubmitted.last_run_id)
            if not latest
            else record.run_id
        )

        return self.model_copy(
            update={
                "resubmitted": Resubmission(
                    times=self.times_submitted + 1,
                    last_submitted_at=max(self.last_submitted_at, record.submitted_at),
                    last_run_id=last_run,
                )
            }
        )


class VerdictRecord(BaseModel):
    """A verdict as the wiki keeps it: the submission it decided, when, by which run."""

    model_config = _FROZEN

    submission_id: UUID
    verdict: Verdict
    decided_at: AwareDatetime
    run_id: UUID | None = None

    @field_validator("decided_at")
    @classmethod
    def in_utc(
        cls,
        decided_at: datetime,
    ) -> datetime:
        """Keep when it was decided as the same moment in UTC."""

        return _utc(decided_at)


class ClaimRecord(BaseModel):
    """An accepted claim: the submission it came from, its kind, when, and what it covers.

    A correction covers the claim it replaced; an overlay covers the claim
    it stands in place of while it lasts.
    """

    model_config = _FROZEN

    id: UUID = Field(default_factory=uuid4)
    claim: Claim
    submission_id: UUID
    kind: SubmissionKind
    accepted_at: AwareDatetime
    covers: UUID | None = None

    @field_validator("accepted_at")
    @classmethod
    def in_utc(
        cls,
        accepted_at: datetime,
    ) -> datetime:
        """Keep when it was accepted as the same moment in UTC."""

        return _utc(accepted_at)


class ClaimEndKind(StrEnum):
    """Why a claim stopped standing."""

    SUPERSEDED = "superseded"
    RETIRED = "retired"
    EXPIRED = "expired"
    REJUDGED = "rejudged"


class ClaimEnd(BaseModel):
    """When and why a claim stopped standing.

    A superseded claim names the claim that replaced it; a retired one says
    why, and may name the submission that retired it; an expired one ended
    when its lifetime did; a rejudged one names the submission that judged
    its own again (ADR 0169).
    """

    model_config = _FROZEN

    claim_id: UUID
    kind: ClaimEndKind
    ended_at: AwareDatetime
    by: UUID | None = None
    reason: str = Field(default="", max_length=MAX_REASON_LENGTH)

    @field_validator("ended_at")
    @classmethod
    def in_utc(
        cls,
        ended_at: datetime,
    ) -> datetime:
        """Keep when it ended as the same moment in UTC."""

        return _utc(ended_at)

    @model_validator(mode="after")
    def check_kind(
        self,
    ) -> Self:
        """Require a superseded claim to name its successor, and a retired one a reason."""

        if self.kind == ClaimEndKind.SUPERSEDED and self.by is None:
            raise ValueError("A superseded claim names the claim that replaced it.")

        if self.kind == ClaimEndKind.RETIRED and not self.reason.strip():
            raise ValueError("A retired claim says why.")

        if self.kind == ClaimEndKind.REJUDGED and self.by is None:
            raise ValueError("A rejudged claim names the submission that judged it again.")

        return self


class Rejudging(BaseModel):
    """A submission made again to be judged again, and what broke its verdict (ADR 0169).

    `submission_id` is the submission made again, `rejudges` the one judged
    again, `verdict` that one's verdict, and `broken_by` the end of a claim
    the verdict rested on: the event that made it.
    """

    model_config = _FROZEN

    submission_id: UUID
    rejudges: UUID
    verdict: VerdictRecord
    broken_by: ClaimEnd
    at: AwareDatetime

    @field_validator("at")
    @classmethod
    def in_utc(
        cls,
        at: datetime,
    ) -> datetime:
        """Keep when it was made as the same moment in UTC."""

        return _utc(at)

    @model_validator(mode="after")
    def check_verdict(
        self,
    ) -> Self:
        """Require the verdict of the submission judged again, resting on the claim that ended."""

        if self.submission_id == self.rejudges:
            raise ValueError("A submission is judged again as another submission.")

        if self.verdict.submission_id != self.rejudges:
            raise ValueError("A rejudging names the verdict of the submission it judges again.")

        if self.broken_by.claim_id not in self.verdict.verdict.rests_on:
            raise ValueError("A verdict is broken only by the end of a claim it rests on.")

        return self


class ClaimHistory(BaseModel):
    """One accepted claim, and its end if it has one."""

    model_config = _FROZEN

    record: ClaimRecord
    end: ClaimEnd | None = None

    def stands_at(
        self,
        moment: datetime,
    ) -> bool:
        """Return whether the claim stood at a moment: accepted by then, not ended, still live."""

        return (
            self.record.accepted_at <= moment
            and self.record.claim.lifetime.live_at(moment)
            and (self.end is None or moment < self.end.ended_at)
        )


class ClaimWeight(BaseModel):
    """A weighing workflow's result for a claim: a cache, never evidence.

    It is kept for the claim's evidence as it was weighed, by its digest,
    for the weigher's revision and for a reader's view (empty for every
    reader's); once the claim's evidence changes, it no longer answers for
    the claim. What `weight` holds is the weigher's to say. `seen` is how
    often the evidence weighed had been seen then, every item's sightings
    added, so a weighing pass weighs it again once it is seen twice as
    often, and keeps that weight beside the earlier one; the latest answers
    (ADR 0169).
    """

    model_config = _FROZEN

    claim_id: UUID
    evidence_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    weigher: WorkflowRevision
    view: str = Field(default="", max_length=MAX_SUBMISSION_KEY_LENGTH)
    weight: JsonValue
    weighed_at: AwareDatetime
    run_id: UUID | None = None
    seen: int | None = Field(default=None, ge=1)

    @field_validator("weighed_at")
    @classmethod
    def in_utc(
        cls,
        weighed_at: datetime,
    ) -> datetime:
        """Keep when it was weighed as the same moment in UTC."""

        return _utc(weighed_at)

    @property
    def key(
        self,
    ) -> tuple[UUID, str, UUID, int, str, int]:
        """Return what a weight is kept once under: claim, evidence, weigher, view and sightings.

        A weight kept with no count of sightings is kept under 0.
        """

        return (
            self.claim_id,
            self.evidence_digest,
            self.weigher.workflow_id,
            self.weigher.revision,
            self.view,
            0 if self.seen is None else self.seen,
        )


class Standing(BaseModel):
    """What stands for a subject and scope at a moment: its base claim, and a live overlay."""

    model_config = _FROZEN

    subject_id: UUID
    scope: str
    at: AwareDatetime
    base: ClaimRecord | None = None
    overlay: ClaimRecord | None = None

    @property
    def claim(
        self,
    ) -> ClaimRecord | None:
        """Return what a reader is given: a live overlay in place of the base claim."""

        return self.overlay if self.overlay is not None else self.base


def standing_of(
    history: Sequence[ClaimHistory],
    subject_id: UUID,
    scope: str,
    at: datetime,
) -> Standing:
    """Return what stands for a subject and scope at a moment, from its claims' history.

    Of the claims standing then, the latest accepted base claim is the base,
    and the latest accepted overlay stands in its place.
    """

    standing = [
        entry.record
        for entry in history
        if entry.record.claim.subject_id == subject_id
        and entry.record.claim.scope == scope
        and entry.stands_at(at)
    ]

    def latest(
        records: list[ClaimRecord],
    ) -> ClaimRecord | None:
        return max(records, key=lambda record: (record.accepted_at, str(record.id)), default=None)

    return Standing(
        subject_id=subject_id,
        scope=scope,
        at=at,
        base=latest([record for record in standing if record.kind != SubmissionKind.OVERLAY]),
        overlay=latest([record for record in standing if record.kind == SubmissionKind.OVERLAY]),
    )


def _expired(
    history: Sequence[ClaimHistory],
    now: datetime,
) -> tuple[ClaimEnd, ...]:
    """Return the end of each claim whose lifetime has run out and whose end is not kept."""

    return tuple(
        ClaimEnd(claim_id=entry.record.id, kind=ClaimEndKind.EXPIRED, ended_at=until)
        for entry in history
        if entry.end is None
        and entry.record.claim.lifetime.kind == LifetimeKind.SHORT_LIVED
        and (until := entry.record.claim.lifetime.until) is not None
        and until <= now
    )


# Repositories


class WikiRepository(Protocol):
    """Keep the wiki: subjects, submissions, verdicts, claims and their ends."""

    def revision(
        self,
    ) -> int:
        """Return the wiki's revision: 0 until something is kept, raised by every change since.

        A subject kept, a submission kept or folded, a decision, a submission
        made again, a weight kept and the ends of lapsed lifetimes each raise
        it once. Grants are kept apart, and do not.
        """

        ...

    def add_subject(
        self,
        subject: Subject,
    ) -> Subject:
        """Keep a subject.

        Raises:
            WikiConflictError: A subject with its id is already kept.
        """

        ...

    def subject(
        self,
        subject_id: UUID,
    ) -> Subject | None:
        """Return a subject, or None when none has that id."""

        ...

    def subjects(
        self,
    ) -> tuple[Subject, ...]:
        """Return every subject, by name."""

        ...

    def record_submission(
        self,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a submission, or return the one already kept under its key.

        Raises:
            WikiConflictError: A submission with its id is already kept, or
                another submission is kept under its key.
        """

        ...

    def submission(
        self,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return a submission, or None when none has that id."""

        ...

    def submissions(
        self,
        subject_id: UUID,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission proposing a claim of a subject, oldest first."""

        ...

    def waiting(
        self,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission with no verdict yet, oldest first (ADR 0169)."""

        ...

    def record_decision(
        self,
        verdict: VerdictRecord,
        claims: Sequence[ClaimRecord] = (),
        ends: Sequence[ClaimEnd] = (),
        subjects: Sequence[Subject] = (),
    ) -> None:
        """Keep a verdict, the subjects and claims it accepted, and the claims it ended, together.

        Raises:
            WikiConflictError: The submission is not kept or already has a
                verdict, a subject or a claim is already kept, a claim names
                another submission, or a claim to end is not kept or has
                already ended.
        """

        ...

    def record_rejudging(
        self,
        record: SubmissionRecord,
        rejudging: Rejudging,
    ) -> SubmissionRecord:
        """Keep a submission made again to be judged again, never folded nor counted as seen.

        Raises:
            WikiConflictError: The record is not the rejudging's, a
                submission with its id is already kept, the submission judged
                again is not kept or is undecided, or it is already judged
                again.
        """

        ...

    def rejudging(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return what a submission made again judges again, or None when it is no rejudging."""

        ...

    def rejudged(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return the rejudging of a submission, or None when it was not judged again."""

        ...

    def claim(
        self,
        claim_id: UUID,
    ) -> ClaimHistory | None:
        """Return one accepted claim and its end, or None when none has that id."""

        ...

    def record_weight(
        self,
        weight: ClaimWeight,
    ) -> ClaimWeight:
        """Keep a claim's weight, or return the one kept under the same key.

        The key is the claim, the digest of its evidence, the weigher
        revision, the reader's view and how often the evidence was seen.

        Raises:
            WikiConflictError: The claim is not kept.
        """

        ...

    def weights(
        self,
        claim_id: UUID,
    ) -> tuple[ClaimWeight, ...]:
        """Return every weight kept of a claim, oldest first."""

        ...

    def verdict(
        self,
        submission_id: UUID,
    ) -> VerdictRecord | None:
        """Return the verdict of a submission, or None while it waits."""

        ...

    def history(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted of a subject, with its end, oldest first."""

        ...

    def linking(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted that links to a subject, with its end, oldest first."""

        ...

    def record_expiries(
        self,
        now: datetime,
    ) -> tuple[ClaimEnd, ...]:
        """Keep the end of every claim whose lifetime ran out by now, and return them."""

        ...

    def receipt(
        self,
        submission_id: UUID,
    ) -> Receipt | None:
        """Return where a submission stands, or None when none has that id."""

        ...

    def standing(
        self,
        subject_id: UUID,
        scope: str,
        at: datetime,
    ) -> Standing:
        """Return what stands for a subject and scope at a moment."""

        ...


class _Reads:
    """What every repository works out from what it keeps."""

    def submission(
        self,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        raise NotImplementedError

    def verdict(
        self,
        submission_id: UUID,
    ) -> VerdictRecord | None:
        raise NotImplementedError

    def history(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        raise NotImplementedError

    def receipt(
        self,
        submission_id: UUID,
    ) -> Receipt | None:
        """Return where a submission stands, or None when none has that id."""

        record = self.submission(submission_id)

        if record is None:
            return None

        waiting = Receipt.waiting(record.id, record.submitted_at)
        decided = self.verdict(submission_id)

        if decided is None:
            return waiting

        return Receipt.decided(waiting, decided.verdict, decided.decided_at)

    def standing(
        self,
        subject_id: UUID,
        scope: str,
        at: datetime,
    ) -> Standing:
        """Return what stands for a subject and scope at a moment."""

        return standing_of(self.history(subject_id), subject_id, scope, at)


def _check_decision(
    verdict: VerdictRecord,
    claims: Sequence[ClaimRecord],
    ends: Sequence[ClaimEnd],
) -> None:
    """Refuse a decision whose claims name another submission, or that ends a claim twice.

    Raises:
        WikiConflictError: It does.
    """

    if any(record.submission_id != verdict.submission_id for record in claims):
        raise WikiConflictError("A decision accepts only claims of the submission it decides.")

    if len({record.id for record in claims}) != len(claims):
        raise WikiConflictError("A decision accepts each claim once.")

    if len({end.claim_id for end in ends}) != len(ends):
        raise WikiConflictError("A decision ends each claim once.")


def _advance(
    session: Session,
) -> None:
    """Raise the wiki's revision by one, in the transaction that changed it."""

    session.execute(
        """
        INSERT INTO wiki_revision (id, revision) VALUES (1, 1)
        ON CONFLICT (id) DO UPDATE SET revision = wiki_revision.revision + 1
        """
    )


def _check_rejudging(
    record: SubmissionRecord,
    rejudging: Rejudging,
) -> None:
    """Refuse a submission made again that is not the rejudging's, or is made under a key.

    Raises:
        WikiConflictError: It is.
    """

    if record.id != rejudging.submission_id:
        raise WikiConflictError(
            f"Submission {record.id} is kept as a rejudging of another, {rejudging.submission_id}."
        )

    if record.key is not None or record.resubmitted is not None:
        raise WikiConflictError("A submission made again to be judged again has no key.")


class InMemoryWikiRepository(_Reads):
    """Keep the wiki in memory, for one process."""

    def __init__(self) -> None:
        self._subjects: dict[UUID, Subject] = {}
        self._submissions: dict[UUID, SubmissionRecord] = {}
        self._keys: dict[str, UUID] = {}
        self._verdicts: dict[UUID, VerdictRecord] = {}
        self._claims: dict[UUID, ClaimRecord] = {}
        self._ends: dict[UUID, ClaimEnd] = {}
        self._weights: dict[tuple[UUID, str, UUID, int, str, int], ClaimWeight] = {}
        self._seen: dict[str, EvidenceSighting] = {}
        self._rejudgings: dict[UUID, Rejudging] = {}
        self._revision = 0

    def revision(
        self,
    ) -> int:
        """Return the wiki's revision."""

        return self._revision

    def add_subject(
        self,
        subject: Subject,
    ) -> Subject:
        """Keep a subject."""

        if subject.id in self._subjects:
            raise WikiConflictError(f"Subject {subject.id} is already kept.")

        self._subjects[subject.id] = subject
        self._revision += 1

        return subject

    def subject(
        self,
        subject_id: UUID,
    ) -> Subject | None:
        """Return a subject, or None."""

        return self._subjects.get(subject_id)

    def subjects(
        self,
    ) -> tuple[Subject, ...]:
        """Return every subject, by name."""

        return tuple(sorted(self._subjects.values(), key=_by_name))

    def record_submission(
        self,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a submission, fold it into the same one kept, or return the one under its key."""

        identity = submission_identity(record.submission, record.evidence, root_run_id=None)

        if record.key is not None and record.key in self._keys:
            kept = self._submissions[self._keys[record.key]]

            return _refreshed(_same(kept, identity, record.key), self._seen)

        if record.id in self._submissions:
            raise WikiConflictError(f"Submission {record.id} is already kept.")

        same = [
            kept
            for kept in self._submissions.values()
            if submission_identity(kept.submission, kept.evidence, root_run_id=None) == identity
        ]
        latest = max(same, key=_by_submitted, default=None)

        if latest is not None and self._folds(latest, record.submitted_at):
            folded = latest.again(record)
            self._submissions[folded.id] = folded
        else:
            folded = record
            self._submissions[record.id] = record

        _count(self._seen, record)
        self._revision += 1

        if record.key is not None:
            self._keys[record.key] = folded.id

        return _refreshed(folded, self._seen)

    def _folds(
        self,
        kept: SubmissionRecord,
        at: datetime,
    ) -> bool:
        """Return whether the same submission made at a moment folds into one kept."""

        verdict = self._verdicts.get(kept.id)

        return _folds(
            None if verdict is None else verdict.verdict,
            [
                ClaimHistory(record=claim, end=self._ends.get(claim.id))
                for claim in self._claims.values()
                if claim.submission_id == kept.id
            ],
            at,
        )

    def submission(
        self,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return a submission, or None."""

        record = self._submissions.get(submission_id)

        return None if record is None else _refreshed(record, self._seen)

    def submissions(
        self,
        subject_id: UUID,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission proposing a claim of a subject, oldest first."""

        return tuple(
            sorted(
                (
                    _refreshed(record, self._seen)
                    for record in self._submissions.values()
                    if subject_id in record.subject_ids
                ),
                key=_by_submitted,
            )
        )

    def waiting(
        self,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission with no verdict yet, oldest first."""

        return tuple(
            sorted(
                (
                    _refreshed(record, self._seen)
                    for record in self._submissions.values()
                    if record.id not in self._verdicts
                ),
                key=_by_submitted,
            )
        )

    def record_decision(
        self,
        verdict: VerdictRecord,
        claims: Sequence[ClaimRecord] = (),
        ends: Sequence[ClaimEnd] = (),
        subjects: Sequence[Subject] = (),
    ) -> None:
        """Keep a verdict, its subjects and claims and the ends it made, together."""

        _check_decision(verdict, claims, ends)

        for subject in subjects:
            if subject.id in self._subjects:
                raise WikiConflictError(f"Subject {subject.id} is already kept.")

        if verdict.submission_id not in self._submissions:
            raise WikiConflictError(f"Submission {verdict.submission_id} is not kept.")

        if verdict.submission_id in self._verdicts:
            raise WikiConflictError(f"Submission {verdict.submission_id} is already decided.")

        for record in claims:
            if record.id in self._claims:
                raise WikiConflictError(f"Claim {record.id} is already kept.")

        accepted = {record.id for record in claims}

        for end in ends:
            if end.claim_id not in self._claims and end.claim_id not in accepted:
                raise WikiConflictError(f"Claim {end.claim_id} is not kept.")

            if end.claim_id in self._ends:
                raise WikiConflictError(f"Claim {end.claim_id} has already ended.")

        self._subjects.update((subject.id, subject) for subject in subjects)
        self._verdicts[verdict.submission_id] = verdict
        self._claims.update((record.id, record) for record in claims)
        self._ends.update((end.claim_id, end) for end in ends)
        self._revision += 1

    def record_rejudging(
        self,
        record: SubmissionRecord,
        rejudging: Rejudging,
    ) -> SubmissionRecord:
        """Keep a submission made again to be judged again."""

        _check_rejudging(record, rejudging)

        if record.id in self._submissions:
            raise WikiConflictError(f"Submission {record.id} is already kept.")

        if rejudging.rejudges not in self._verdicts:
            raise WikiConflictError(
                f"Submission {rejudging.rejudges} is not kept or not decided; only a verdict is "
                "judged again."
            )

        if rejudging.rejudges in self._rejudged:
            raise WikiConflictError(
                f"Submission {rejudging.rejudges} is already judged again, as "
                f"{self._rejudged[rejudging.rejudges].submission_id}."
            )

        self._submissions[record.id] = record
        self._rejudgings[record.id] = rejudging
        self._revision += 1

        return _refreshed(record, self._seen)

    @property
    def _rejudged(
        self,
    ) -> dict[UUID, Rejudging]:
        return {kept.rejudges: kept for kept in self._rejudgings.values()}

    def rejudging(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return what a submission made again judges again, or None."""

        return self._rejudgings.get(submission_id)

    def rejudged(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return the rejudging of a submission, or None."""

        return self._rejudged.get(submission_id)

    def claim(
        self,
        claim_id: UUID,
    ) -> ClaimHistory | None:
        """Return one accepted claim and its end, or None."""

        record = self._claims.get(claim_id)

        return None if record is None else ClaimHistory(record=record, end=self._ends.get(claim_id))

    def record_weight(
        self,
        weight: ClaimWeight,
    ) -> ClaimWeight:
        """Keep a claim's weight, or return the one kept under the same key."""

        if weight.claim_id not in self._claims:
            raise WikiConflictError(f"Claim {weight.claim_id} is not kept.")

        if weight.key not in self._weights:
            self._weights[weight.key] = weight
            self._revision += 1

        return self._weights[weight.key]

    def weights(
        self,
        claim_id: UUID,
    ) -> tuple[ClaimWeight, ...]:
        """Return every weight kept of a claim, oldest first."""

        return tuple(
            sorted(
                (weight for weight in self._weights.values() if weight.claim_id == claim_id),
                key=_by_weighed,
            )
        )

    def verdict(
        self,
        submission_id: UUID,
    ) -> VerdictRecord | None:
        """Return the verdict of a submission, or None."""

        return self._verdicts.get(submission_id)

    def history(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted of a subject, with its end, oldest first."""

        return tuple(
            sorted(
                (
                    ClaimHistory(record=record, end=self._ends.get(record.id))
                    for record in self._claims.values()
                    if record.claim.subject_id == subject_id
                ),
                key=_by_accepted,
            )
        )

    def linking(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted that links to a subject, with its end, oldest first."""

        return tuple(
            sorted(
                (
                    ClaimHistory(record=record, end=self._ends.get(record.id))
                    for record in self._claims.values()
                    if record.claim.links_to == subject_id
                ),
                key=_by_accepted,
            )
        )

    def record_expiries(
        self,
        now: datetime,
    ) -> tuple[ClaimEnd, ...]:
        """Keep the end of every claim whose lifetime ran out by now."""

        expired = _expired(
            [
                ClaimHistory(record=record, end=self._ends.get(record.id))
                for record in self._claims.values()
            ],
            now,
        )
        self._ends.update((end.claim_id, end) for end in expired)

        if expired:
            self._revision += 1

        return expired


class SqlWikiRepository(_Reads):
    """Keep the wiki in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def add_subject(
        self,
        subject: Subject,
    ) -> Subject:
        """Keep a subject."""

        try:
            with self._database.transaction() as session:
                session.execute(
                    "INSERT INTO wiki_subjects (id, name, document) VALUES (?, ?, ?)",
                    (str(subject.id), subject.name, subject.model_dump_json()),
                )
                _advance(session)
        except IntegrityError as exc:
            raise WikiConflictError(f"Subject {subject.id} is already kept.") from exc

        return subject

    def subject(
        self,
        subject_id: UUID,
    ) -> Subject | None:
        """Return a subject, or None."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM wiki_subjects WHERE id = ?", (str(subject_id),)
            )

        return None if row is None else Subject.model_validate_json(_document(row))

    def subjects(
        self,
    ) -> tuple[Subject, ...]:
        """Return every subject, by name."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall("SELECT document FROM wiki_subjects")

        return tuple(
            sorted((Subject.model_validate_json(_document(row)) for row in rows), key=_by_name)
        )

    def record_submission(
        self,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a submission, fold it into the same one kept, or return the one under its key."""

        identity = submission_identity(record.submission, record.evidence, root_run_id=None)

        with self._database.transaction(lock="wiki_submissions") as session:
            if record.key is not None:
                named = _named(session, record.key)

                if named is not None:
                    row = session.fetchone(
                        "SELECT identity, document FROM wiki_submissions WHERE id = ?", (named,)
                    )

                    assert row is not None, "A key names a submission the wiki keeps."

                    (found,) = _loaded(session, WIKI_ROOT, (_document(row, 1),))

                    return _same(found, identity, record.key, _document(row))

            if (
                session.fetchone("SELECT id FROM wiki_submissions WHERE id = ?", (str(record.id),))
                is not None
            ):
                raise WikiConflictError(f"Submission {record.id} is already kept.")

            latest = session.fetchone(
                """
                SELECT document FROM wiki_submissions
                WHERE identity = ?
                ORDER BY submitted_at DESC, id DESC
                """,
                (identity,),
            )
            candidate = (
                None if latest is None else _loaded(session, WIKI_ROOT, (_document(latest),))[0]
            )

            if candidate is not None and _sql_folds(session, candidate, record.submitted_at):
                folded = candidate.again(record)
                session.execute(
                    "UPDATE wiki_submissions SET document = ? WHERE id = ?",
                    (_referencing(folded), str(folded.id)),
                )
            else:
                folded = record
                session.execute(
                    """
                    INSERT INTO wiki_submissions (
                        id,
                        identity,
                        run_id,
                        submitted_at,
                        digest,
                        document
                    )
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(record.id),
                        identity,
                        None if record.run_id is None else str(record.run_id),
                        record.submitted_at.isoformat(),
                        shape_digest(record.submission),
                        _referencing(record),
                    ),
                )

                for subject_id in record.subject_ids:
                    session.execute(
                        """
                        INSERT INTO wiki_submission_subjects (submission_id, subject_id)
                        VALUES (?, ?)
                        """,
                        (str(record.id), str(subject_id)),
                    )

            seen = _counted(session, WIKI_ROOT, record)
            _advance(session)

            if record.key is not None:
                _name(session, record.key, WIKI_ROOT, folded.id)

        return _refreshed(folded, seen)

    def submission(
        self,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return a submission, or None."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM wiki_submissions WHERE id = ?", (str(submission_id),)
            )

            if row is None:
                return None

            (record,) = _loaded(session, WIKI_ROOT, (_document(row),))

        return record

    def submissions(
        self,
        subject_id: UUID,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission proposing a claim of a subject, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT wiki_submissions.document
                FROM wiki_submissions
                JOIN wiki_submission_subjects
                    ON wiki_submission_subjects.submission_id = wiki_submissions.id
                WHERE wiki_submission_subjects.subject_id = ?
                """,
                (str(subject_id),),
            )
            records = _loaded(session, WIKI_ROOT, [_document(row) for row in rows])

        return tuple(sorted(records, key=_by_submitted))

    def waiting(
        self,
    ) -> tuple[SubmissionRecord, ...]:
        """Return every submission with no verdict yet, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT wiki_submissions.document
                FROM wiki_submissions
                LEFT JOIN wiki_verdicts
                    ON wiki_verdicts.submission_id = wiki_submissions.id
                WHERE wiki_verdicts.submission_id IS NULL
                """
            )
            records = _loaded(session, WIKI_ROOT, [_document(row) for row in rows])

        return tuple(sorted(records, key=_by_submitted))

    def record_decision(
        self,
        verdict: VerdictRecord,
        claims: Sequence[ClaimRecord] = (),
        ends: Sequence[ClaimEnd] = (),
        subjects: Sequence[Subject] = (),
    ) -> None:
        """Keep a verdict, its subjects and claims and the ends it made, together."""

        _check_decision(verdict, claims, ends)

        with self._database.transaction(lock="wiki_verdicts") as session:
            submission = str(verdict.submission_id)

            for subject in subjects:
                if not _absent(
                    session, "SELECT id FROM wiki_subjects WHERE id = ?", str(subject.id)
                ):
                    raise WikiConflictError(f"Subject {subject.id} is already kept.")

            if _absent(session, "SELECT id FROM wiki_submissions WHERE id = ?", submission):
                raise WikiConflictError(f"Submission {submission} is not kept.")

            if not _absent(
                session,
                "SELECT submission_id FROM wiki_verdicts WHERE submission_id = ?",
                submission,
            ):
                raise WikiConflictError(f"Submission {submission} is already decided.")

            for record in claims:
                if not _absent(session, "SELECT id FROM wiki_claims WHERE id = ?", str(record.id)):
                    raise WikiConflictError(f"Claim {record.id} is already kept.")

            accepted = {record.id for record in claims}

            for end in ends:
                claim = str(end.claim_id)

                if end.claim_id not in accepted and _absent(
                    session, "SELECT id FROM wiki_claims WHERE id = ?", claim
                ):
                    raise WikiConflictError(f"Claim {claim} is not kept.")

                if not _absent(
                    session, "SELECT claim_id FROM wiki_claim_ends WHERE claim_id = ?", claim
                ):
                    raise WikiConflictError(f"Claim {claim} has already ended.")

            session.execute(
                """
                INSERT INTO wiki_verdicts (submission_id, run_id, decided_at, document)
                VALUES (?, ?, ?, ?)
                """,
                (
                    submission,
                    None if verdict.run_id is None else str(verdict.run_id),
                    verdict.decided_at.isoformat(),
                    verdict.model_dump_json(),
                ),
            )

            for subject in subjects:
                session.execute(
                    "INSERT INTO wiki_subjects (id, name, document) VALUES (?, ?, ?)",
                    (str(subject.id), subject.name, subject.model_dump_json()),
                )

            for record in claims:
                until = record.claim.lifetime.until
                session.execute(
                    """
                    INSERT INTO wiki_claims (
                        id,
                        submission_id,
                        subject_id,
                        scope,
                        accepted_at,
                        ends_at,
                        links_to,
                        document
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(record.id),
                        submission,
                        str(record.claim.subject_id),
                        record.claim.scope,
                        record.accepted_at.isoformat(),
                        None if until is None else until.isoformat(),
                        None if record.claim.links_to is None else str(record.claim.links_to),
                        record.model_dump_json(),
                    ),
                )

            _insert_ends(session, ends)
            _advance(session)

    def revision(
        self,
    ) -> int:
        """Return the wiki's revision."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone("SELECT revision FROM wiki_revision WHERE id = 1")

        return (
            0 if row is None else require_integer(row[0], "The wiki's revision was not a number.")
        )

    def verdict(
        self,
        submission_id: UUID,
    ) -> VerdictRecord | None:
        """Return the verdict of a submission, or None."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM wiki_verdicts WHERE submission_id = ?",
                (str(submission_id),),
            )

        return None if row is None else VerdictRecord.model_validate_json(_document(row))

    def history(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted of a subject, with its end, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT wiki_claims.document, wiki_claim_ends.document
                FROM wiki_claims
                LEFT JOIN wiki_claim_ends ON wiki_claim_ends.claim_id = wiki_claims.id
                WHERE wiki_claims.subject_id = ?
                """,
                (str(subject_id),),
            )

        return tuple(sorted((_history(row) for row in rows), key=_by_accepted))

    def linking(
        self,
        subject_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return every claim accepted that links to a subject, with its end, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT wiki_claims.document, wiki_claim_ends.document
                FROM wiki_claims
                LEFT JOIN wiki_claim_ends ON wiki_claim_ends.claim_id = wiki_claims.id
                WHERE wiki_claims.links_to = ?
                """,
                (str(subject_id),),
            )

        return tuple(sorted((_history(row) for row in rows), key=_by_accepted))

    def record_rejudging(
        self,
        record: SubmissionRecord,
        rejudging: Rejudging,
    ) -> SubmissionRecord:
        """Keep a submission made again to be judged again, and what it judges again, together.

        Its evidence is the evidence of the submission judged again, kept
        already, and is not counted again.
        """

        _check_rejudging(record, rejudging)
        rejudges = str(rejudging.rejudges)

        with self._database.transaction(lock="wiki_submissions") as session:
            if not _absent(session, "SELECT id FROM wiki_submissions WHERE id = ?", str(record.id)):
                raise WikiConflictError(f"Submission {record.id} is already kept.")

            if _absent(
                session, "SELECT submission_id FROM wiki_verdicts WHERE submission_id = ?", rejudges
            ):
                raise WikiConflictError(
                    f"Submission {rejudges} is not kept or not decided; only a verdict is judged "
                    "again."
                )

            kept = session.fetchone(
                "SELECT submission_id FROM wiki_rejudgings WHERE rejudges = ?", (rejudges,)
            )

            if kept is not None:
                raise WikiConflictError(
                    f"Submission {rejudges} is already judged again, as {_document(kept)}."
                )

            session.execute(
                """
                INSERT INTO wiki_submissions (
                    id,
                    identity,
                    run_id,
                    submitted_at,
                    digest,
                    document
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    str(record.id),
                    submission_identity(record.submission, record.evidence, root_run_id=None),
                    None,
                    record.submitted_at.isoformat(),
                    shape_digest(record.submission),
                    _referencing(record),
                ),
            )

            for subject_id in record.subject_ids:
                session.execute(
                    """
                    INSERT INTO wiki_submission_subjects (submission_id, subject_id)
                    VALUES (?, ?)
                    """,
                    (str(record.id), str(subject_id)),
                )

            session.execute(
                """
                INSERT INTO wiki_rejudgings (submission_id, rejudges, at, document)
                VALUES (?, ?, ?, ?)
                """,
                (
                    str(record.id),
                    rejudges,
                    rejudging.at.isoformat(),
                    rejudging.model_dump_json(),
                ),
            )
            _advance(session)
            (stored,) = _loaded(session, WIKI_ROOT, (_referencing(record),))

        return stored

    def rejudging(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return what a submission made again judges again, or None."""

        return self._rejudging(
            "SELECT document FROM wiki_rejudgings WHERE submission_id = ?", submission_id
        )

    def rejudged(
        self,
        submission_id: UUID,
    ) -> Rejudging | None:
        """Return the rejudging of a submission, or None."""

        return self._rejudging(
            "SELECT document FROM wiki_rejudgings WHERE rejudges = ?", submission_id
        )

    def _rejudging(
        self,
        query: str,
        submission_id: UUID,
    ) -> Rejudging | None:
        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(query, (str(submission_id),))

        return None if row is None else Rejudging.model_validate_json(_document(row))

    def claim(
        self,
        claim_id: UUID,
    ) -> ClaimHistory | None:
        """Return one accepted claim and its end, or None."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                """
                SELECT wiki_claims.document, wiki_claim_ends.document
                FROM wiki_claims
                LEFT JOIN wiki_claim_ends ON wiki_claim_ends.claim_id = wiki_claims.id
                WHERE wiki_claims.id = ?
                """,
                (str(claim_id),),
            )

        return None if row is None else _history(row)

    def record_weight(
        self,
        weight: ClaimWeight,
    ) -> ClaimWeight:
        """Keep a claim's weight, or return the one kept under the same key."""

        claim_id, digest, workflow_id, revision, view, seen = weight.key

        with self._database.transaction(lock="wiki_claim_weights") as session:
            if _absent(session, "SELECT id FROM wiki_claims WHERE id = ?", str(claim_id)):
                raise WikiConflictError(f"Claim {claim_id} is not kept.")

            kept = session.fetchone(
                """
                SELECT document FROM wiki_claim_weights
                WHERE claim_id = ? AND evidence_digest = ? AND workflow_id = ?
                    AND revision = ? AND view = ? AND seen = ?
                """,
                (str(claim_id), digest, str(workflow_id), revision, view, seen),
            )

            if kept is not None:
                return ClaimWeight.model_validate_json(_document(kept))

            session.execute(
                """
                INSERT INTO wiki_claim_weights (
                    claim_id,
                    evidence_digest,
                    workflow_id,
                    revision,
                    view,
                    seen,
                    weighed_at,
                    document
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(claim_id),
                    digest,
                    str(workflow_id),
                    revision,
                    view,
                    seen,
                    weight.weighed_at.isoformat(),
                    weight.model_dump_json(),
                ),
            )
            _advance(session)

        return weight

    def weights(
        self,
        claim_id: UUID,
    ) -> tuple[ClaimWeight, ...]:
        """Return every weight kept of a claim, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM wiki_claim_weights WHERE claim_id = ?", (str(claim_id),)
            )

        return tuple(
            sorted(
                (ClaimWeight.model_validate_json(_document(row)) for row in rows), key=_by_weighed
            )
        )

    def record_expiries(
        self,
        now: datetime,
    ) -> tuple[ClaimEnd, ...]:
        """Keep the end of every claim whose lifetime ran out by now."""

        with self._database.transaction(lock="wiki_claim_ends") as session:
            rows = session.fetchall(
                """
                SELECT wiki_claims.document, wiki_claim_ends.document
                FROM wiki_claims
                LEFT JOIN wiki_claim_ends ON wiki_claim_ends.claim_id = wiki_claims.id
                WHERE wiki_claims.ends_at IS NOT NULL AND wiki_claim_ends.claim_id IS NULL
                """
            )
            expired = _expired([_history(row) for row in rows], now)
            _insert_ends(session, expired)

            if expired:
                _advance(session)

        return expired


class SQLiteWikiRepository(SqlWikiRepository):
    """Keep the wiki in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


# A tree's own memory


class RunMemory(Protocol):
    """Keep what each tree not started for production submitted, for that tree alone.

    It never reaches the wiki: no judge sees it, and no other tree reads it.
    A submission written under a key is written once, as in the wiki.
    """

    def record_submission(
        self,
        root_run_id: UUID,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a tree's submission, or return the one already kept under its key.

        Raises:
            WikiConflictError: A submission with its id is already kept, or
                another submission is kept under its key.
        """

        ...

    def submission(
        self,
        root_run_id: UUID,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return one of a tree's submissions, or None."""

        ...

    def submissions(
        self,
        root_run_id: UUID,
        subject_id: UUID | None = None,
    ) -> tuple[SubmissionRecord, ...]:
        """Return a tree's submissions, of one subject or all, oldest first."""

        ...


class InMemoryRunMemory:
    """Keep each tree's own memory in memory, for one process."""

    def __init__(self) -> None:
        self._submissions: dict[UUID, tuple[UUID, SubmissionRecord]] = {}
        self._keys: dict[str, UUID] = {}
        self._seen: dict[UUID, dict[str, EvidenceSighting]] = {}

    def record_submission(
        self,
        root_run_id: UUID,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a tree's submission, fold it into the same one, or return the one under its key."""

        seen = self._seen.setdefault(root_run_id, {})
        identity = submission_identity(record.submission, record.evidence, root_run_id=root_run_id)

        if record.key is not None and record.key in self._keys:
            root, kept = self._submissions[self._keys[record.key]]

            return _refreshed(_same(kept, identity, record.key, root=root), self._seen[root])

        if record.id in self._submissions:
            raise WikiConflictError(f"Submission {record.id} is already kept.")

        same = [
            kept
            for root, kept in self._submissions.values()
            if root == root_run_id
            and submission_identity(kept.submission, kept.evidence, root_run_id=root) == identity
        ]
        latest = max(same, key=_by_submitted, default=None)
        folded = record if latest is None else latest.again(record)
        self._submissions[folded.id] = (root_run_id, folded)
        _count(seen, record)

        if record.key is not None:
            self._keys[record.key] = folded.id

        return _refreshed(folded, seen)

    def submission(
        self,
        root_run_id: UUID,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return one of a tree's submissions, or None."""

        kept = self._submissions.get(submission_id)

        if kept is None or kept[0] != root_run_id:
            return None

        return _refreshed(kept[1], self._seen[root_run_id])

    def submissions(
        self,
        root_run_id: UUID,
        subject_id: UUID | None = None,
    ) -> tuple[SubmissionRecord, ...]:
        """Return a tree's submissions, of one subject or all, oldest first."""

        return tuple(
            sorted(
                (
                    _refreshed(record, self._seen[root])
                    for root, record in self._submissions.values()
                    if root == root_run_id
                    and (subject_id is None or subject_id in record.subject_ids)
                ),
                key=_by_submitted,
            )
        )


class SqlRunMemory:
    """Keep each tree's own memory in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def record_submission(
        self,
        root_run_id: UUID,
        record: SubmissionRecord,
    ) -> SubmissionRecord:
        """Keep a tree's submission, fold it into the same one, or return the one under its key."""

        root = str(root_run_id)
        identity = submission_identity(record.submission, record.evidence, root_run_id=root_run_id)

        with self._database.transaction(lock="wiki_run_memory") as session:
            if record.key is not None:
                named = _named(session, record.key)

                if named is not None:
                    row = session.fetchone(
                        "SELECT root_run_id, identity, document FROM wiki_run_memory WHERE id = ?",
                        (named,),
                    )

                    assert row is not None, "A key names a submission a tree keeps."

                    (found,) = _loaded(session, _document(row), (_document(row, 2),))

                    return _same(found, identity, record.key, _document(row, 1))

            if not _absent(session, "SELECT id FROM wiki_run_memory WHERE id = ?", str(record.id)):
                raise WikiConflictError(f"Submission {record.id} is already kept.")

            latest = session.fetchone(
                """
                SELECT document FROM wiki_run_memory
                WHERE root_run_id = ? AND identity = ?
                ORDER BY submitted_at DESC, id DESC
                """,
                (root, identity),
            )

            if latest is not None:
                (candidate,) = _loaded(session, root, (_document(latest),))
                folded = candidate.again(record)
                session.execute(
                    "UPDATE wiki_run_memory SET document = ? WHERE id = ?",
                    (_referencing(folded), str(folded.id)),
                )
            else:
                folded = record
                session.execute(
                    """
                    INSERT INTO wiki_run_memory (
                        id,
                        root_run_id,
                        identity,
                        submitted_at,
                        document
                    )
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        str(record.id),
                        root,
                        identity,
                        record.submitted_at.isoformat(),
                        _referencing(record),
                    ),
                )

            seen = _counted(session, root, record)

            if record.key is not None:
                _name(session, record.key, root, folded.id)

        return _refreshed(folded, seen)

    def submission(
        self,
        root_run_id: UUID,
        submission_id: UUID,
    ) -> SubmissionRecord | None:
        """Return one of a tree's submissions, or None."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                "SELECT document FROM wiki_run_memory WHERE id = ? AND root_run_id = ?",
                (str(submission_id), str(root_run_id)),
            )

            if row is None:
                return None

            (record,) = _loaded(session, str(root_run_id), (_document(row),))

        return record

    def submissions(
        self,
        root_run_id: UUID,
        subject_id: UUID | None = None,
    ) -> tuple[SubmissionRecord, ...]:
        """Return a tree's submissions, of one subject or all, oldest first."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                "SELECT document FROM wiki_run_memory WHERE root_run_id = ?",
                (str(root_run_id),),
            )
            records = _loaded(session, str(root_run_id), [_document(row) for row in rows])

        return tuple(
            sorted(
                (
                    record
                    for record in records
                    if subject_id is None or subject_id in record.subject_ids
                ),
                key=_by_submitted,
            )
        )


class SQLiteRunMemory(SqlRunMemory):
    """Keep each tree's own memory in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


def _same(
    kept: SubmissionRecord,
    identity: str,
    key: str,
    kept_identity: str | None = None,
    *,
    root: UUID | None = None,
) -> SubmissionRecord:
    """Return the submission kept under a key, refusing another one under it.

    Raises:
        WikiConflictError: The kept submission is not the one written again.
    """

    known = (
        kept_identity
        if kept_identity is not None
        else submission_identity(kept.submission, kept.evidence, root_run_id=root)
    )

    if known != identity:
        raise WikiConflictError(f"Another submission is already kept under key {key!r}.")

    return kept


def _folds(
    verdict: Verdict | None,
    claims: Sequence[ClaimHistory],
    at: datetime,
) -> bool:
    """Return whether the same submission made at a moment folds into one kept.

    It does while the kept one waits, was rejected or found insufficient, or
    was accepted and every claim it made still stands then.
    """

    if verdict is None or verdict.decision != VerdictDecision.ACCEPT:
        return True

    return all(
        (entry.end is None or at < entry.end.ended_at) and entry.record.claim.lifetime.live_at(at)
        for entry in claims
    )


def _sql_folds(
    session: Session,
    kept: SubmissionRecord,
    at: datetime,
) -> bool:
    """Return whether the same submission made at a moment folds into one the database keeps."""

    decided = session.fetchone(
        "SELECT document FROM wiki_verdicts WHERE submission_id = ?", (str(kept.id),)
    )
    rows = session.fetchall(
        """
        SELECT wiki_claims.document, wiki_claim_ends.document
        FROM wiki_claims
        LEFT JOIN wiki_claim_ends ON wiki_claim_ends.claim_id = wiki_claims.id
        WHERE wiki_claims.submission_id = ?
        """,
        (str(kept.id),),
    )

    return _folds(
        None if decided is None else VerdictRecord.model_validate_json(_document(decided)).verdict,
        [_history(row) for row in rows],
        at,
    )


def _named(
    session: Session,
    key: str,
) -> str | None:
    """Return the submission a step attempt's key answers with, or None."""

    row = session.fetchone(
        "SELECT submission_id FROM wiki_submission_keys WHERE submission_key = ?", (key,)
    )

    return None if row is None else _document(row)


def _name(
    session: Session,
    key: str,
    root: str,
    submission_id: UUID,
) -> None:
    """Keep the submission a step attempt's key answers with."""

    session.execute(
        """
        INSERT INTO wiki_submission_keys (submission_key, root_run_id, submission_id)
        VALUES (?, ?, ?)
        """,
        (key, root, str(submission_id)),
    )


def _referencing(
    record: SubmissionRecord,
) -> str:
    """Return a submission as kept: its evidence named, with when each item was given to it."""

    data = record.model_dump(mode="json")
    del data["submission"]["evidence"]
    data["evidence"] = [
        {"id": item.id, "given_at": item.evidence.given_at.isoformat()} for item in record.evidence
    ]

    return json.dumps(data)


def _content(
    item: RecordedEvidence,
) -> str:
    """Return an item of evidence as kept once: what makes it the item it is."""

    return json.dumps(
        {
            "evidence": item.evidence.model_dump(mode="json", exclude={"given_at"}),
            "attested": item.attested,
            "sensitivity": None if item.sensitivity is None else item.sensitivity.value,
        }
    )


def _count(
    seen: dict[str, EvidenceSighting],
    record: SubmissionRecord,
) -> None:
    """Count each item of a submission's evidence in sightings kept in memory."""

    for item in record.evidence:
        before = seen.get(item.id)
        seen[item.id] = item.seen if before is None else _again(before, item)


def _again(
    before: EvidenceSighting,
    item: RecordedEvidence,
) -> EvidenceSighting:
    """Return a sighting counting an item seen once more, as it was recorded this time."""

    return before.seen_again(
        given_at=item.evidence.given_at,
        recorded_at=item.seen.last_recorded_at,
        run_id=item.seen.last_run_id,
    )


def _counted(
    session: Session,
    root: str,
    record: SubmissionRecord,
) -> dict[str, EvidenceSighting]:
    """Keep each item of a submission's evidence once where it is written, counting it.

    Return the sighting of each item as it now stands.
    """

    seen: dict[str, EvidenceSighting] = {}

    for item in record.evidence:
        row = session.fetchone(
            "SELECT sighting FROM wiki_evidence WHERE root_run_id = ? AND id = ?",
            (root, item.id),
        )

        if row is None:
            seen[item.id] = item.seen
            session.execute(
                """
                INSERT INTO wiki_evidence (root_run_id, id, document, sighting)
                VALUES (?, ?, ?, ?)
                """,
                (root, item.id, _content(item), item.seen.model_dump_json()),
            )
        else:
            seen[item.id] = _again(EvidenceSighting.model_validate_json(_document(row)), item)
            session.execute(
                "UPDATE wiki_evidence SET sighting = ? WHERE root_run_id = ? AND id = ?",
                (seen[item.id].model_dump_json(), root, item.id),
            )

    return seen


def _refreshed(
    record: SubmissionRecord,
    seen: Mapping[str, EvidenceSighting],
) -> SubmissionRecord:
    """Return a submission with each item of its evidence counted as it now stands."""

    return record.model_copy(
        update={
            "evidence": tuple(
                item.model_copy(update={"seen": seen[item.id]}) for item in record.evidence
            )
        }
    )


_IN_BATCH: Final = 500
"""How many items of evidence one query reads at most."""


def _loaded(
    session: Session,
    root: str,
    documents: Iterable[str],
) -> list[SubmissionRecord]:
    """Return submissions as kept, each with its evidence read where it was written."""

    kept = [json.loads(document) for document in documents]
    named = sorted({str(item["id"]) for data in kept for item in data["evidence"]})
    found: dict[str, tuple[dict[str, JsonValue], JsonValue]] = {}

    for start in range(0, len(named), _IN_BATCH):
        batch = named[start : start + _IN_BATCH]
        places = ", ".join("?" for _ in batch)
        rows = session.fetchall(
            f"""
            SELECT id, document, sighting FROM wiki_evidence
            WHERE root_run_id = ? AND id IN ({places})
            """,
            (root, *batch),
        )

        for row in rows:
            found[_document(row)] = (json.loads(_document(row, 1)), json.loads(_document(row, 2)))

    records: list[SubmissionRecord] = []

    for data in kept:
        items: list[dict[str, JsonValue]] = []

        for reference in data["evidence"]:
            content, sighting = found[str(reference["id"])]
            given = content["evidence"]

            assert isinstance(given, dict)

            items.append(
                {
                    "id": reference["id"],
                    "evidence": {**given, "given_at": reference["given_at"]},
                    "seen": sighting,
                    "attested": content["attested"],
                    "sensitivity": content["sensitivity"],
                }
            )

        data["evidence"] = items
        data["submission"]["evidence"] = [item["evidence"] for item in items]
        records.append(SubmissionRecord.model_validate(data))

    return records


def _absent(
    session: Session,
    query: str,
    value: str,
) -> bool:
    """Return whether a query for one value finds nothing."""

    return session.fetchone(query, (value,)) is None


def _insert_ends(
    session: Session,
    ends: Sequence[ClaimEnd],
) -> None:
    """Keep the ends of claims."""

    for end in ends:
        session.execute(
            "INSERT INTO wiki_claim_ends (claim_id, kind, ended_at, document) VALUES (?, ?, ?, ?)",
            (str(end.claim_id), end.kind.value, end.ended_at.isoformat(), end.model_dump_json()),
        )


def _document(
    row: Row,
    index: int = 0,
) -> str:
    """Return a row's JSON document."""

    return require_text(row[index], "A wiki document was not text.")


def _history(
    row: Row,
) -> ClaimHistory:
    """Return a claim and its end from a row of both documents."""

    return ClaimHistory(
        record=ClaimRecord.model_validate_json(_document(row)),
        end=None if row[1] is None else ClaimEnd.model_validate_json(_document(row, 1)),
    )


def _by_name(
    subject: Subject,
) -> tuple[str, str]:
    """Order subjects by name, ignoring case, then by id."""

    return subject.name.casefold(), str(subject.id)


def _by_submitted(
    record: SubmissionRecord,
) -> tuple[datetime, str]:
    """Order submissions oldest first."""

    return record.submitted_at, str(record.id)


def _by_weighed(
    weight: ClaimWeight,
) -> tuple[datetime, str]:
    """Order weights oldest first."""

    return weight.weighed_at, weight.evidence_digest


def _by_accepted(
    entry: ClaimHistory,
) -> tuple[datetime, str]:
    """Order claims oldest accepted first."""

    return entry.record.accepted_at, str(entry.record.id)


__all__ = [
    "MAX_SUBMISSION_KEY_LENGTH",
    "WIKI_TABLES",
    "ClaimEnd",
    "ClaimEndKind",
    "ClaimHistory",
    "ClaimRecord",
    "ClaimWeight",
    "InMemoryRunMemory",
    "InMemoryWikiRepository",
    "Rejudging",
    "RunMemory",
    "SQLiteRunMemory",
    "SqlRunMemory",
    "SQLiteWikiRepository",
    "SqlWikiRepository",
    "Standing",
    "SubmissionRecord",
    "VerdictRecord",
    "WikiConflictError",
    "WikiRepository",
    "standing_of",
]
