"""What a step may do with the wiki: submit, ask after a submission, and read (ADR 0165).

A step of a tree started for production submits to the wiki; any other
step's submissions are its tree's own memory, which no judge sees and no
other tree reads. A step attempt writes each of its submissions once, keyed
by its run, step, attempt and the submission's position, so a resumed
attempt finds what it already wrote. Outside any run, what a caller submits
is their own word, and goes to the wiki.

Evidence that says its source is the caller is checked against the caller
the tree records, and attested when the instance authenticated them; any
other source is the submitting workflow's word, kept as given. Evidence is
kept with the label of the run that recorded it.

A step reads as its run: its caller's compartment, the compartments granted
that caller, and `everyone`, under its run's label. What it is shown is
worked out from the evidence it may see, and nothing else. A verdict's
reasons are worked out from everything its judge was given, so a reader
who may not see all of that is shown the decision and when it was made,
with the verdict withheld (ADR 0169).
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Final
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from azathoth.context import Caller, StepLineage
from azathoth.sensitivity import Sensitivity, stored_sensitivity
from azathoth.wiki.compartments import (
    CompartmentGrants,
    InMemoryCompartmentGrants,
    Reader,
    granted,
    run_reader,
)
from azathoth.wiki.contracts import judged_records
from azathoth.wiki.judging import Veracity, WikiJudging
from azathoth.wiki.pages import ReachedSubject, SubjectPage, page_of, reached_members
from azathoth.wiki.recall import RecallAnswer, recall
from azathoth.wiki.shapes import (
    Receipt,
    RecordedEvidence,
    Subject,
    Submission,
    WorkflowRevision,
)
from azathoth.wiki.storage import (
    ClaimHistory,
    RunMemory,
    Standing,
    SubmissionRecord,
    WikiRepository,
    standing_of,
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
    sensitivity: Sensitivity | None = None,
) -> tuple[RecordedEvidence, ...]:
    """Return a submission's evidence as the engine records it, under a run's label.

    Raises:
        WikiSubmissionError: Evidence says its source is the caller, and
            there is no caller, or its source names someone else.
    """

    recorded: list[RecordedEvidence] = []
    label = None if sensitivity is None else stored_sensitivity(sensitivity)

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
            RecordedEvidence.first(
                item,
                recorded_at=now,
                run_id=run_id,
                attested=item.source_is_caller and caller is not None and caller.authenticated,
                sensitivity=label,
            )
        )

    return tuple(recorded)


def shown_receipt(
    wiki: WikiRepository,
    receipt: Receipt,
    reader: Reader,
) -> Receipt:
    """Return a receipt as a reader is shown it: its verdict only if they may see what it rests on.

    A reader who may not see all the evidence the judge was given is shown
    the decision and when it was made, with the verdict withheld.
    """

    if receipt.verdict is None:
        return receipt

    for record in judged_records(wiki, receipt.submission_id):
        if reader.project(record) != record:
            return receipt.without_verdict()

    return receipt


class WikiReading(BaseModel):
    """What a reader is shown of one subject and scope: what stands, its history, submissions.

    Only claims and submissions with evidence the reader may see are in it,
    and each submission shows only that evidence. `own` holds what the
    reading run's tree submitted to its own memory, when it was not started
    for production. `view` is what weights for this reader are kept under.
    """

    model_config = _FROZEN

    subject: Subject | None
    scope: str
    at: AwareDatetime
    standing: Standing
    history: tuple[ClaimHistory, ...]
    submissions: tuple[SubmissionRecord, ...]
    own: tuple[SubmissionRecord, ...] = ()
    view: str = ""


class WikiAccess:
    """Submit to, ask after and read the wiki, as a step of some tree, or outside any run."""

    def __init__(
        self,
        wiki: WikiRepository,
        memory: RunMemory,
        grants: CompartmentGrants | None = None,
        weigher: Callable[[], WorkflowRevision | None] | None = None,
    ) -> None:
        """Reach a wiki, its runs' memory and its grants.

        `weigher` names the weigher revision whose weights a recall gives as
        each claim's confidence, when one is in production (ADR 0170).
        """

        self._wiki = wiki
        self._memory = memory
        self._grants: CompartmentGrants = (
            grants if grants is not None else InMemoryCompartmentGrants()
        )
        self._weigher = weigher

    def reader(
        self,
        step: StepLineage | None,
    ) -> Reader:
        """Return what a step reads as; outside any run, one that sees everything."""

        if step is None:
            return Reader.anyone()

        held = frozenset() if step.caller is None else granted(self._grants, step.caller.principal)

        return run_reader(step.caller, held, step.sensitivity)

    def submit(
        self,
        submission: Submission,
        *,
        step: StepLineage | None,
        position: int = 0,
        caller: Caller | None = None,
        sensitivity: Sensitivity | None = None,
        now: datetime | None = None,
    ) -> Receipt:
        """Keep a submission where the step's tree writes, and return its receipt.

        A step's caller and label are its tree's; `caller` and `sensitivity`
        are who submits outside any run, and the label they give it.

        Raises:
            WikiSubmissionError: A claim names a subject neither kept nor
                introduced, a subject it introduces is already kept as
                another, or its evidence names a caller it cannot.
            WikiConflictError: Another submission was written under the
                step attempt's key at this position.
        """

        moment = now if now is not None else datetime.now(UTC)
        introduced = {subject.id for subject in submission.subjects}

        for subject in submission.subjects:
            known = self._wiki.subject(subject.id)

            if known is not None and known != subject:
                raise WikiSubmissionError(
                    f"Subject {subject.id} is already kept as {known.name!r}."
                )

        for claim in submission.claims:
            if claim.subject_id not in introduced and self._wiki.subject(claim.subject_id) is None:
                raise WikiSubmissionError(
                    f"Subject {claim.subject_id} is not kept; a submission may introduce it."
                )

            linked = claim.links_to

            if (
                linked is not None
                and linked not in introduced
                and self._wiki.subject(linked) is None
            ):
                raise WikiSubmissionError(
                    f"Subject {linked} a claim links to is not kept; a submission may introduce it."
                )

        record = SubmissionRecord(
            submission=submission,
            evidence=record_evidence(
                submission,
                caller=step.caller if step is not None else caller,
                run_id=None if step is None else step.step.run_id,
                now=moment,
                sensitivity=step.sensitivity if step is not None else sensitivity,
            ),
            submitted_at=moment,
            run_id=None if step is None else step.step.run_id,
            key=None if step is None else submission_key(step, position),
        )

        if step is None or step.production:
            kept = self._wiki.record_submission(record)
            receipt = self._wiki.receipt(kept.id)

            assert receipt is not None

            if step is None:
                return receipt

            return shown_receipt(self._wiki, receipt, self.reader(step))

        kept = self._memory.record_submission(step.root.run_id, record)

        return Receipt.waiting(kept.id, kept.submitted_at)

    def receipt(
        self,
        submission_id: UUID,
        *,
        step: StepLineage | None,
        reader: Reader | None = None,
    ) -> Receipt | None:
        """Return where a submission stands, or None when the reader may see none of it.

        A step asks as its run, and may ask after what its tree keeps to
        itself. Its verdict is withheld unless the reader may see everything
        its judge was given.
        """

        shown_to = reader if reader is not None else self.reader(step)
        record = self._wiki.submission(submission_id)

        if record is not None:
            if shown_to.project(record) is None:
                return None

            receipt = self._wiki.receipt(submission_id)

            return None if receipt is None else shown_receipt(self._wiki, receipt, shown_to)

        if step is None or step.production:
            return None

        own = self._memory.submission(step.root.run_id, submission_id)

        return None if own is None else Receipt.waiting(own.id, own.submitted_at)

    def read(
        self,
        subject_id: UUID,
        *,
        scope: str = "",
        step: StepLineage | None,
        reader: Reader | None = None,
        at: datetime | None = None,
    ) -> WikiReading:
        """Return what a reader is shown of a subject and scope.

        A step reads as its run unless a reader is given.
        """

        moment = at if at is not None else datetime.now(UTC)
        shown_to = reader if reader is not None else self.reader(step)
        submissions: dict[UUID, SubmissionRecord | None] = {}

        def shown(
            submission_id: UUID,
        ) -> SubmissionRecord | None:
            if submission_id not in submissions:
                record = self._wiki.submission(submission_id)
                submissions[submission_id] = None if record is None else shown_to.project(record)

            return submissions[submission_id]

        history = tuple(
            entry for entry in self._wiki.history(subject_id) if shown(entry.record.submission_id)
        )
        visible = tuple(
            projected
            for record in self._wiki.submissions(subject_id)
            if (projected := shown(record.id)) is not None
        )
        own = (
            ()
            if step is None or step.production
            else self._memory.submissions(step.root.run_id, subject_id)
        )
        subject = self._wiki.subject(subject_id)

        return WikiReading(
            subject=subject if subject is not None and (history or visible or own) else None,
            scope=scope,
            at=moment,
            standing=standing_of(history, subject_id, scope, moment),
            history=history,
            submissions=visible,
            own=own,
            view=shown_to.view,
        )

    def page(
        self,
        subject_id: UUID,
        *,
        step: StepLineage | None,
        reader: Reader | None = None,
        at: datetime | None = None,
    ) -> SubjectPage:
        """Return a subject's page as a reader is shown it (ADR 0167).

        A step reads as its run unless a reader is given. A page is worked
        out from the claims the wiki accepted only: what a tree not started
        for production submitted is in its own memory, never on a page.
        """

        shown_to = reader if reader is not None else self.reader(step)
        moment = at if at is not None else datetime.now(UTC)

        return page_of(self._wiki, subject_id, reader=shown_to, at=moment)

    def revision(
        self,
    ) -> int:
        """Return the wiki's revision: how many times what it accepted has changed."""

        return self._wiki.revision()

    def veracity(
        self,
        claim_id: UUID,
        *,
        reader: Reader,
        at: datetime,
    ) -> Veracity:
        """Return how far a reader may trust a claim, its confidence the weigher in production's."""

        return WikiJudging(self._wiki).veracity(
            claim_id,
            at=at,
            weigher=None if self._weigher is None else self._weigher(),
            reader=reader,
        )

    def members(
        self,
        topic_id: UUID,
        *,
        reader: Reader,
        at: datetime,
        depth: int = 1,
    ) -> tuple[ReachedSubject, ...]:
        """Return the subjects in a topic, and in theirs, down to a depth, as a reader sees them.

        Raises:
            ValueError: The depth is below 1 or above `MAX_TOPIC_DEPTH`.
        """

        return reached_members(self._wiki, topic_id, reader=reader, at=at, depth=depth)

    def recall(
        self,
        asked: str,
        *,
        step: StepLineage | None,
        limit: int = 10,
        reader: Reader | None = None,
        at: datetime | None = None,
    ) -> RecallAnswer:
        """Return what the wiki knows of what was asked, as a reader is shown it (ADR 0170).

        A step recalls as its run unless a reader is given, by names and
        aliases, or else by the words a description shares; each claim's
        confidence is the weigher in production's weight. The answer names
        the wiki's revision it read and when.

        Raises:
            ValueError: `asked` is empty or too long, or `limit` is out of
                range.
        """

        shown_to = reader if reader is not None else self.reader(step)
        moment = at if at is not None else datetime.now(UTC)

        return recall(
            self._wiki,
            asked,
            reader=shown_to,
            at=moment,
            weigher=None if self._weigher is None else self._weigher(),
            limit=limit,
        )


__all__ = [
    "WikiAccess",
    "WikiReading",
    "WikiSubmissionError",
    "record_evidence",
    "shown_receipt",
    "submission_key",
]
