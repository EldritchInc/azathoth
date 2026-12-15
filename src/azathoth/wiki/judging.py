"""The seams judging and weighing workflows reach the wiki through (ADR 0165).

A judge is a workflow; the engine only keeps what it decides. A verdict is
recorded for the judge revision the instance runs as its judge, and only a
verdict naming that revision is kept. An acceptance changes what stands, by
its kind: a new fact stands where no claim does, a correction supersedes the
claim standing, which is kept, and an overlay stands in its place while it
lives. Its subjects are kept with it. A submission refused by these rules is
left waiting, and nothing of the verdict is kept.

A verdict rests on claims. When one of them stops standing other than by
running out its lifetime, the verdict is broken, and `queue_rejudging`
makes its submission again, as a new submission naming the verdict and the
end that broke it, to be judged again (ADR 0169). A verdict resting on a
claim whose own submission waits to be judged again waits for it: when that
one is decided, its claims end and break what rests on them in turn, so
re-judging runs down in the order verdicts depend on each other. A verdict
rests only on claims kept before it, so every walk ends. Deciding a
submission made again ends the claims still standing of the one it judges
again, unless the judge finds the evidence insufficient, which leaves them
standing.

A weight is a weighing workflow's result for a claim. It is kept as a cache
for the claim's evidence as it was weighed, by digest, and answers for the
claim only while that evidence is the claim's. A weight for a narrower
reader is of the evidence that reader may see, kept under its view.
"""

from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from azathoth.revisions import json_digest
from azathoth.wiki.compartments import Reader
from azathoth.wiki.shapes import (
    LifetimeKind,
    Receipt,
    RecordedEvidence,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WorkflowRevision,
)
from azathoth.wiki.storage import (
    ClaimEnd,
    ClaimEndKind,
    ClaimHistory,
    ClaimRecord,
    ClaimWeight,
    Rejudging,
    SubmissionRecord,
    VerdictRecord,
    WikiConflictError,
    WikiRepository,
)


class WikiJudgingError(ValueError):
    """A verdict or a weight cannot be kept as it stands."""


class ReviewState(StrEnum):
    """Why a decided submission is under review (ADR 0169)."""

    BROKEN = "broken"
    """Its verdict is broken; it waits to be made again, by the next pass or once what it
    rests on is judged again."""

    REJUDGING = "rejudging"
    """It was made again and waits to be judged again."""

    INSUFFICIENT = "insufficient"
    """It was judged again and found short of evidence, which leaves its claims standing."""


class ClaimStanding(StrEnum):
    """How a claim stands for a reader (ADR 0170)."""

    ACCEPTED = "accepted"
    """It stands, and its verdict holds."""

    UNDER_REVIEW = "under_review"
    """It stands at its last accepted value while its submission is under review."""

    ENDED = "ended"
    """It no longer stands: it ended, or its lifetime ran out."""


class EvidenceKindSeen(BaseModel):
    """How many items of one kind of evidence a claim rests on, and how often they were seen.

    It names no one: what a reader learns of evidence it may not see is how
    much of what kind there is, never who gave it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str
    attested: bool
    items: int = Field(ge=1)
    times_seen: int = Field(ge=1)


class Veracity(BaseModel):
    """How far a reader may trust a claim: its standing, its weight, what it rests on (ADR 0170).

    `confidence` is the named weigher's weight for the reader's view while
    the claim's evidence is the evidence weighed, or None. `evidence` counts
    the kinds of evidence the reader may see; `last_seen` is when any of it
    was last given. `lapsed` says its lifetime ran out by when it was read.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: UUID
    standing: ClaimStanding
    confidence: JsonValue = None
    weighed_by: WorkflowRevision | None = None
    evidence: tuple[EvidenceKindSeen, ...] = ()
    accepted_at: AwareDatetime
    last_seen: AwareDatetime | None = None
    lifetime_ends: AwareDatetime | None = None
    lapsed: bool = False


class UnderReview(BaseModel):
    """A decided submission under review: its claims standing, and why (ADR 0169).

    Readers see its claims' last accepted values, flagged with this.
    `broken_by` is the end of a claim its verdict rested on; `rejudging` is
    the submission made again to judge it again, the latest of a chain;
    `missing` is what that one was found short of. A reader not shown the
    verdict's reasons is shown neither the end nor what was missing.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    submission_id: UUID
    claims: tuple[UUID, ...] = Field(
        description="Its claims standing, shown with their last accepted values.",
    )
    state: ReviewState
    broken_by: ClaimEnd | None = Field(
        default=None,
        description="The end of a claim its verdict rested on, or None where reasons are withheld.",
    )
    rejudging: UUID | None = None
    missing: tuple[str, ...] = ()

    def withheld(
        self,
    ) -> "UnderReview":
        """Return this review without the end that broke the verdict, or what was missing.

        Both are the verdict's reasons.
        """

        return self.model_copy(update={"broken_by": None, "missing": ()})


def _by_submitted(
    record: SubmissionRecord,
) -> tuple[datetime, str]:
    """Order submissions oldest first."""

    return record.submitted_at, str(record.id)


def _breaks(
    end: ClaimEnd | None,
    made: set[UUID],
    at: datetime,
) -> bool:
    """Return whether a claim's end, by then, breaks a verdict that did not make it.

    `made` holds the verdict's submission and the claims its acceptance kept.
    A claim running out its lifetime breaks nothing.
    """

    return (
        end is not None
        and end.kind != ClaimEndKind.EXPIRED
        and end.ended_at <= at
        and end.by not in made
    )


def times_seen(
    evidence: tuple[RecordedEvidence, ...],
) -> int:
    """Return how often evidence was seen, every item's sightings added."""

    return sum(item.seen.times for item in evidence)


def evidence_digest(
    evidence: tuple[RecordedEvidence, ...],
) -> str:
    """Return the digest a claim's evidence is weighed under: its items, by identity.

    How often each item was seen is not part of it, so evidence seen again
    leaves a weight answering for its claim (ADR 0166).
    """

    identities: list[JsonValue] = [identity for identity in sorted(item.id for item in evidence)]

    return json_digest(identities)


class WikiJudging:
    """Record what the instance's judge decided, and what its weighers made of each claim."""

    def __init__(
        self,
        wiki: WikiRepository,
    ) -> None:
        self._wiki = wiki

    def record_verdict(
        self,
        submission_id: UUID,
        verdict: Verdict,
        *,
        judge: WorkflowRevision,
        run_id: UUID | None = None,
        now: datetime | None = None,
    ) -> Receipt:
        """Keep a verdict of a submission, as the judge revision the instance runs.

        Raises:
            WikiJudgingError: The verdict names another judge revision, the
                submission is not in the wiki or is decided, the acceptance
                does not fit what stands, or it rests on a claim not kept.
        """

        moment = now if now is not None else datetime.now(UTC)

        if verdict.judge != judge:
            raise WikiJudgingError(
                f"The verdict names judge {verdict.judge.workflow_id} revision "
                f"{verdict.judge.revision}, but this instance's judge is {judge.workflow_id} "
                f"revision {judge.revision}."
            )

        record = self._wiki.submission(submission_id)

        if record is None:
            raise WikiJudgingError(
                f"Submission {submission_id} is not in the wiki; a tree's own memory is never "
                "judged."
            )

        if self._wiki.verdict(submission_id) is not None:
            raise WikiJudgingError(f"Submission {submission_id} is already decided.")

        for claim_id in verdict.rests_on:
            if self._wiki.claim(claim_id) is None:
                raise WikiJudgingError(f"The verdict rests on claim {claim_id}, which is not kept.")

        kept = VerdictRecord(
            submission_id=submission_id, verdict=verdict, decided_at=moment, run_id=run_id
        )

        ending = self._rejudged_ends(submission_id, verdict.decision, moment)

        if verdict.decision != VerdictDecision.ACCEPT:
            self._wiki.record_decision(kept, (), ending)
        else:
            claims, ends = self._accepted(
                record.submission.kind,
                verdict,
                record.id,
                moment,
                frozenset(end.claim_id for end in ending),
            )
            introduced = tuple(
                subject
                for subject in record.submission.subjects
                if self._wiki.subject(subject.id) is None
            )
            self._wiki.record_decision(kept, claims, [*ending, *ends], introduced)

        receipt = self._wiki.receipt(submission_id)

        assert receipt is not None

        return receipt

    def _rejudged_ends(
        self,
        submission_id: UUID,
        decision: VerdictDecision,
        now: datetime,
    ) -> tuple[ClaimEnd, ...]:
        """Return the ends a decision of a submission made again makes of the one it judges again.

        The claims still standing of every submission it judges again, back
        through any judged again before and found short of evidence, end,
        rejudged by the submission made again, unless the decision finds the
        evidence insufficient too; any other submission ends none.
        """

        if decision == VerdictDecision.INSUFFICIENT:
            return ()

        return tuple(
            ClaimEnd(
                claim_id=history.record.id,
                kind=ClaimEndKind.REJUDGED,
                ended_at=now,
                by=submission_id,
            )
            for earlier in self._judged_again(submission_id)
            for history in self._claims_of(earlier)
            if history.stands_at(now)
        )

    def _judged_again(
        self,
        submission_id: UUID,
    ) -> tuple[UUID, ...]:
        """Return the submissions a submission made again judges again, latest first.

        A submission made again may judge again one that was itself made
        again; the chain ends at the submission first made.
        """

        chain: list[UUID] = []
        rejudging = self._wiki.rejudging(submission_id)

        while rejudging is not None:
            chain.append(rejudging.rejudges)
            rejudging = self._wiki.rejudging(rejudging.rejudges)

        return tuple(chain)

    def review(
        self,
        submission_id: UUID,
        at: datetime | None = None,
    ) -> UnderReview | None:
        """Return why a decided submission is under review at a moment, or None when it is not.

        It is under review while its verdict is broken and it waits to be
        made again, while the submission made again of it, or the latest of
        a chain of them, waits to be judged again, and once that one is found
        short of evidence, which leaves its claims standing. It names the
        claims of its own still standing, the end that broke its verdict,
        the submission made again, and what was missing.
        """

        moment = at if at is not None else datetime.now(UTC)
        decided = self._wiki.verdict(submission_id)

        if decided is None or decided.decided_at > moment:
            return None

        mine = self._claims_of(submission_id)
        standing = tuple(history.record.id for history in mine if history.stands_at(moment))
        latest = self._wiki.rejudged(submission_id)

        if latest is None or latest.at > moment:
            made = {history.record.id for history in mine} | {submission_id}
            end = next(
                (
                    history.end
                    for claim_id in decided.verdict.rests_on
                    if (history := self._wiki.claim(claim_id)) is not None
                    and _breaks(history.end, made, moment)
                ),
                None,
            )

            if end is None:
                return None

            return UnderReview(
                submission_id=submission_id,
                claims=standing,
                state=ReviewState.BROKEN,
                broken_by=end,
            )

        rejudging = latest

        while (further := self._wiki.rejudged(rejudging.submission_id)) is not None and (
            further.at <= moment
        ):
            rejudging = further

        verdict = self._wiki.verdict(rejudging.submission_id)

        if verdict is not None and verdict.decided_at <= moment:
            if verdict.verdict.decision != VerdictDecision.INSUFFICIENT:
                return None

            return UnderReview(
                submission_id=submission_id,
                claims=standing,
                state=ReviewState.INSUFFICIENT,
                broken_by=latest.broken_by,
                rejudging=rejudging.submission_id,
                missing=verdict.verdict.missing,
            )

        return UnderReview(
            submission_id=submission_id,
            claims=standing,
            state=ReviewState.REJUDGING,
            broken_by=latest.broken_by,
            rejudging=rejudging.submission_id,
        )

    def _claims_of(
        self,
        submission_id: UUID,
    ) -> tuple[ClaimHistory, ...]:
        """Return the claims a submission's acceptance kept, with their ends."""

        record = self._wiki.submission(submission_id)

        if record is None:
            return ()

        return tuple(
            history
            for subject_id in record.subject_ids
            for history in self._wiki.history(subject_id)
            if history.record.submission_id == submission_id
        )

    def queue_rejudging(
        self,
        now: datetime | None = None,
    ) -> tuple[Rejudging, ...]:
        """Make each submission whose verdict is broken again, to be judged again; return them.

        A verdict is broken when a claim it rests on stopped standing other
        than by running out its lifetime, and not by that verdict's own
        decision. A submission already judged again is not made again, nor
        is an acceptance none of whose claims still stands, and a verdict
        resting on a standing claim whose submission is broken or waits to be
        judged again waits for it. Those made again are oldest first, each
        naming the verdict and the end that broke it; nothing is changed.
        """

        moment = now if now is not None else datetime.now(UTC)
        wiki = self._wiki
        claims: dict[UUID, ClaimHistory] = {}
        records: dict[UUID, SubmissionRecord] = {}

        for subject in wiki.subjects():
            claims.update((history.record.id, history) for history in wiki.history(subject.id))
            records.update((record.id, record) for record in wiki.submissions(subject.id))

        own: dict[UUID, list[ClaimHistory]] = {}

        for history in claims.values():
            own.setdefault(history.record.submission_id, []).append(history)

        verdicts: dict[UUID, VerdictRecord] = {}
        pending: set[UUID] = set()
        broken: dict[UUID, ClaimEnd] = {}

        for record in sorted(records.values(), key=_by_submitted):
            again = wiki.rejudged(record.id)

            if again is not None:
                if wiki.verdict(again.submission_id) is None:
                    pending.add(record.id)

                continue

            decided = wiki.verdict(record.id)

            if decided is None:
                continue

            verdicts[record.id] = decided
            mine = own.get(record.id, [])

            if decided.verdict.decision == VerdictDecision.ACCEPT and not any(
                history.stands_at(moment) for history in mine
            ):
                continue

            made = {history.record.id for history in mine} | {record.id}
            end = next(
                (
                    claims[claim_id].end
                    for claim_id in decided.verdict.rests_on
                    if claim_id in claims and _breaks(claims[claim_id].end, made, moment)
                ),
                None,
            )

            if end is not None:
                broken[record.id] = end

        pending |= broken.keys()
        waits: dict[UUID, bool] = {}

        def waiting_on(
            submission_id: UUID,
        ) -> bool:
            """Return whether a verdict rests on a standing claim of a broken or waiting one."""

            if submission_id not in waits:
                decided = verdicts.get(submission_id)
                parents = (
                    {
                        claims[claim_id].record.submission_id
                        for claim_id in decided.verdict.rests_on
                        if claim_id in claims and claims[claim_id].stands_at(moment)
                    }
                    - {submission_id}
                    if decided is not None
                    else set()
                )
                waits[submission_id] = any(
                    parent in pending or waiting_on(parent) for parent in parents
                )

            return waits[submission_id]

        queued: list[Rejudging] = []

        for submission_id, end in broken.items():
            if waiting_on(submission_id):
                continue

            original = records[submission_id]
            record = SubmissionRecord(
                submission=original.submission, evidence=original.evidence, submitted_at=moment
            )
            rejudging = Rejudging(
                submission_id=record.id,
                rejudges=submission_id,
                verdict=verdicts[submission_id],
                broken_by=end,
                at=moment,
            )

            try:
                wiki.record_rejudging(record, rejudging)
            except WikiConflictError:
                continue

            queued.append(rejudging)

        return tuple(queued)

    def _accepted(
        self,
        declared: SubmissionKind | None,
        verdict: Verdict,
        submission_id: UUID,
        now: datetime,
        ending: frozenset[UUID] = frozenset(),
    ) -> tuple[list[ClaimRecord], list[ClaimEnd]]:
        """Return the claims an acceptance keeps and the claims it ends.

        A claim in `ending` ends with the decision, so it does not stand in
        the way of what is accepted.

        Raises:
            WikiJudgingError: The acceptance is not of the kind declared, or
                does not fit what stands.
        """

        kind = verdict.kind

        assert kind is not None

        if declared is not None and kind != declared:
            raise WikiJudgingError(
                f"Submission {submission_id} was submitted as {declared.value}; a judge accepts "
                f"it as that, not as {kind.value}."
            )

        record = self._wiki.submission(submission_id)

        assert record is not None

        claims: list[ClaimRecord] = []
        ends: list[ClaimEnd] = []

        for proposed in record.submission.claims:
            base = self._wiki.standing(proposed.subject_id, proposed.scope, now).base

            if base is not None and base.id in ending:
                base = None
            place = f"subject {proposed.subject_id}" + (
                f" in scope {proposed.scope!r}" if proposed.scope else ""
            )

            if kind == SubmissionKind.NEW_FACT and base is not None:
                raise WikiJudgingError(
                    f"A new fact stands where no claim does, but claim {base.id} stands for "
                    f"{place}; accept it as a correction."
                )

            if kind == SubmissionKind.CORRECTION and base is None:
                raise WikiJudgingError(
                    f"A correction replaces the claim standing, but none stands for {place}; "
                    "accept it as a new fact."
                )

            if (
                kind == SubmissionKind.OVERLAY
                and proposed.lifetime.kind != LifetimeKind.SHORT_LIVED
            ):
                raise WikiJudgingError(
                    f"An overlay's claims are short-lived; the claim of {place} is "
                    f"{proposed.lifetime.kind.value}."
                )

            accepted = ClaimRecord(
                claim=proposed,
                submission_id=submission_id,
                kind=kind,
                accepted_at=now,
                covers=None if base is None or kind == SubmissionKind.NEW_FACT else base.id,
            )
            claims.append(accepted)

            if kind == SubmissionKind.CORRECTION:
                assert base is not None

                ends.append(
                    ClaimEnd(
                        claim_id=base.id,
                        kind=ClaimEndKind.SUPERSEDED,
                        ended_at=now,
                        by=accepted.id,
                    )
                )

        return claims, ends

    def claim_evidence(
        self,
        claim_id: UUID,
        reader: Reader | None = None,
    ) -> tuple[RecordedEvidence, ...]:
        """Return the evidence a claim stands on, or as much of it as a reader may see.

        Raises:
            WikiJudgingError: The claim is not kept.
        """

        entry = self._wiki.claim(claim_id)

        if entry is None:
            raise WikiJudgingError(f"Claim {claim_id} is not kept.")

        record = self._wiki.submission(entry.record.submission_id)

        assert record is not None

        return record.evidence if reader is None else reader.visible(record.evidence)

    def veracity(
        self,
        claim_id: UUID,
        *,
        at: datetime,
        weigher: WorkflowRevision | None = None,
        reader: Reader | None = None,
    ) -> Veracity:
        """Return how far a reader may trust a claim at a moment (ADR 0170).

        A claim standing is under review while its submission is. Its
        confidence is `weigher`'s weight for the reader's view, when one is
        named and weighed the evidence as it is, and its evidence is counted
        by kind of what the reader may see, naming no one.

        Raises:
            WikiJudgingError: The claim is not kept.
        """

        history = self._wiki.claim(claim_id)

        if history is None:
            raise WikiJudgingError(f"Claim {claim_id} is not kept.")

        if not history.stands_at(at):
            standing = ClaimStanding.ENDED
        else:
            review = self.review(history.record.submission_id, at)
            standing = (
                ClaimStanding.UNDER_REVIEW
                if review is not None and claim_id in review.claims
                else ClaimStanding.ACCEPTED
            )

        weight = None if weigher is None else self.weight(claim_id, weigher=weigher, reader=reader)
        evidence = self.claim_evidence(claim_id, reader)
        kinds: dict[tuple[str, bool], tuple[int, int]] = {}

        for item in evidence:
            items, times = kinds.get((item.evidence.kind, item.attested), (0, 0))
            kinds[(item.evidence.kind, item.attested)] = (items + 1, times + item.seen.times)

        until = history.record.claim.lifetime.until

        return Veracity(
            claim_id=claim_id,
            standing=standing,
            confidence=None if weight is None else weight.weight,
            weighed_by=None if weight is None else weight.weigher,
            evidence=tuple(
                EvidenceKindSeen(kind=kind, attested=attested, items=items, times_seen=times)
                for (kind, attested), (items, times) in sorted(kinds.items())
            ),
            accepted_at=history.record.accepted_at,
            last_seen=max((item.seen.last_given_at for item in evidence), default=None),
            lifetime_ends=until,
            lapsed=until is not None and until <= at,
        )

    def record_weight(
        self,
        claim_id: UUID,
        weight: JsonValue,
        *,
        weigher: WorkflowRevision,
        evidence: str,
        reader: Reader | None = None,
        run_id: UUID | None = None,
        now: datetime | None = None,
        seen: int | None = None,
    ) -> ClaimWeight:
        """Keep what a weigher made of a claim's evidence, weighed under its digest.

        For a reader, the evidence weighed is what that reader may see, and
        the weight is kept under the reader's view; otherwise it is all of
        the claim's evidence, kept for every reader. `seen` is how often
        that evidence had been seen when it was weighed.

        Raises:
            WikiJudgingError: The claim is not kept, or its evidence is no
                longer the evidence weighed.
        """

        current = evidence_digest(self.claim_evidence(claim_id, reader))

        if evidence != current:
            raise WikiJudgingError(
                f"Claim {claim_id}'s evidence has changed since it was weighed; weigh it again."
            )

        return self._wiki.record_weight(
            ClaimWeight(
                claim_id=claim_id,
                evidence_digest=evidence,
                weigher=weigher,
                view="" if reader is None else reader.view,
                weight=weight,
                weighed_at=now if now is not None else datetime.now(UTC),
                run_id=run_id,
                seen=seen,
            )
        )

    def weight(
        self,
        claim_id: UUID,
        *,
        weigher: WorkflowRevision,
        reader: Reader | None = None,
    ) -> ClaimWeight | None:
        """Return a weigher's weight of a claim for a reader, while its evidence is the one weighed.

        Raises:
            WikiJudgingError: The claim is not kept.
        """

        current = evidence_digest(self.claim_evidence(claim_id, reader))
        view = "" if reader is None else reader.view

        for kept in reversed(self._wiki.weights(claim_id)):
            if (kept.evidence_digest, kept.weigher, kept.view) == (current, weigher, view):
                return kept

        return None


__all__ = [
    "ClaimStanding",
    "EvidenceKindSeen",
    "ReviewState",
    "UnderReview",
    "Veracity",
    "WikiJudging",
    "WikiJudgingError",
    "evidence_digest",
    "times_seen",
]
