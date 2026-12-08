"""What a step may do with the wiki: submit, ask after a submission, and read (ADR 0165).

A step of a tree started for production submits to the wiki; any other
step's submissions are its tree's own memory, which no judge sees and no
other tree reads. A step attempt writes each of its submissions once, keyed
by its run, step, attempt and the submission's position, so a resumed
attempt finds what it already wrote. Outside any run, what a caller submits
is their own word, and goes to the wiki.

Evidence that says its source is the caller is checked against the caller
the tree records, and attested when the instance authenticated them; any
other source is the submitting workflow's word, kept as given.
"""

from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from azathoth.context import Caller, StepLineage
from azathoth.wiki.shapes import Receipt, RecordedEvidence, Subject, Submission
from azathoth.wiki.storage import (
    ClaimHistory,
    RunMemory,
    Standing,
    SubmissionRecord,
    WikiRepository,
)

_FROZEN: Final = ConfigDict(frozen=True, extra="forbid")


class WikiSubmissionError(ValueError):
    """A submission cannot be kept as it stands."""


def submission_key(
    step: StepLineage,
    position: int,
) -> str:
    """Return the key a step attempt's submission at a position is written once under."""

    if position < 0:
        raise ValueError("A submission's position is 0 or more.")

    attempt = step.step

    return f"azathoth:{attempt.run_id}:{attempt.step_id}:{attempt.attempt}:wiki:{position}"


def record_evidence(
    submission: Submission,
    *,
    caller: Caller | None,
    run_id: UUID | None,
    now: datetime,
) -> tuple[RecordedEvidence, ...]:
    """Return a submission's evidence as the engine records it.

    Raises:
        WikiSubmissionError: Evidence says its source is the caller, and
            there is no caller, or its source names someone else.
    """

    recorded: list[RecordedEvidence] = []

    for item in submission.evidence:
        if item.source_is_caller:
            if caller is None:
                raise WikiSubmissionError(
                    "Evidence says its source is the caller, but no caller is recorded."
                )

            if item.source != caller.principal:
                raise WikiSubmissionError(
                    f"Evidence says its source is the caller, {caller.principal!r}, "
                    f"but names {item.source!r}."
                )

        recorded.append(
            RecordedEvidence(
                evidence=item,
                recorded_at=now,
                run_id=run_id,
                attested=item.source_is_caller and caller is not None and caller.authenticated,
            )
        )

    return tuple(recorded)


class WikiReading(BaseModel):
    """What a step reads of one subject and scope: what stands, its history, its submissions.

    `own` holds what the reading run's tree submitted to its own memory,
    when it was not started for production.
    """

    model_config = _FROZEN

    subject: Subject | None
    scope: str
    at: AwareDatetime
    standing: Standing
    history: tuple[ClaimHistory, ...]
    submissions: tuple[SubmissionRecord, ...]
    own: tuple[SubmissionRecord, ...] = ()


class WikiAccess:
    """Submit to, ask after and read the wiki, as a step of some tree, or outside any run."""

    def __init__(
        self,
        wiki: WikiRepository,
        memory: RunMemory,
    ) -> None:
        self._wiki = wiki
        self._memory = memory

    def submit(
        self,
        submission: Submission,
        *,
        step: StepLineage | None,
        position: int = 0,
        caller: Caller | None = None,
        now: datetime | None = None,
    ) -> Receipt:
        """Keep a submission where the step's tree writes, and return its receipt.

        A step's caller is its tree's; `caller` is who submits outside any run.

        Raises:
            WikiSubmissionError: A claim names a subject neither kept nor
                introduced, a subject it introduces is already kept, or its
                evidence names a caller it cannot.
            WikiConflictError: Another submission was written under the
                step attempt's key at this position.
        """

        moment = now if now is not None else datetime.now(UTC)
        introduced = {subject.id for subject in submission.subjects}

        for subject in submission.subjects:
            if self._wiki.subject(subject.id) is not None:
                raise WikiSubmissionError(f"Subject {subject.id} is already kept.")

        for claim in submission.claims:
            if claim.subject_id not in introduced and self._wiki.subject(claim.subject_id) is None:
                raise WikiSubmissionError(
                    f"Subject {claim.subject_id} is not kept; a submission may introduce it."
                )

        record = SubmissionRecord(
            submission=submission,
            evidence=record_evidence(
                submission,
                caller=step.caller if step is not None else caller,
                run_id=None if step is None else step.step.run_id,
                now=moment,
            ),
            submitted_at=moment,
            run_id=None if step is None else step.step.run_id,
            key=None if step is None else submission_key(step, position),
        )

        if step is None or step.production:
            kept = self._wiki.record_submission(record)
            receipt = self._wiki.receipt(kept.id)

            assert receipt is not None

            return receipt

        kept = self._memory.record_submission(step.root.run_id, record)

        return Receipt.waiting(kept.id, kept.submitted_at)

    def receipt(
        self,
        submission_id: UUID,
        *,
        step: StepLineage | None,
    ) -> Receipt | None:
        """Return where a submission stands, as the wiki or the step's tree keeps it, or None."""

        receipt = self._wiki.receipt(submission_id)

        if receipt is not None or step is None or step.production:
            return receipt

        own = self._memory.submission(step.root.run_id, submission_id)

        return None if own is None else Receipt.waiting(own.id, own.submitted_at)

    def read(
        self,
        subject_id: UUID,
        *,
        scope: str = "",
        step: StepLineage | None,
        at: datetime | None = None,
    ) -> WikiReading:
        """Return what stands of a subject and scope, its history, and the submissions on it."""

        moment = at if at is not None else datetime.now(UTC)
        own = (
            ()
            if step is None or step.production
            else self._memory.submissions(step.root.run_id, subject_id)
        )

        return WikiReading(
            subject=self._wiki.subject(subject_id),
            scope=scope,
            at=moment,
            standing=self._wiki.standing(subject_id, scope, moment),
            history=self._wiki.history(subject_id),
            submissions=self._wiki.submissions(subject_id),
            own=own,
        )


__all__ = [
    "WikiAccess",
    "WikiReading",
    "WikiSubmissionError",
    "record_evidence",
    "submission_key",
]
