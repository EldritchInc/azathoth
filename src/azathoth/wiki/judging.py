"""The seams judging and weighing workflows reach the wiki through (ADR 0165).

A judge is a workflow; the engine only keeps what it decides. A verdict is
recorded for the judge revision the instance runs as its judge, and only a
verdict naming that revision is kept. An acceptance changes what stands, by
its kind: a new fact stands where no claim does, a correction supersedes the
claim standing, which is kept, and an overlay stands in its place while it
lives. Its subjects are kept with it. A submission refused by these rules is
left waiting, and nothing of the verdict is kept.

A weight is a weighing workflow's result for a claim. It is kept as a cache
for the claim's evidence as it was weighed, by digest, and answers for the
claim only while that evidence is the claim's. A weight for a narrower
reader is of the evidence that reader may see, kept under its view.
"""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import JsonValue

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
    ClaimRecord,
    ClaimWeight,
    VerdictRecord,
    WikiRepository,
)


class WikiJudgingError(ValueError):
    """A verdict or a weight cannot be kept as it stands."""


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

        if verdict.decision != VerdictDecision.ACCEPT:
            self._wiki.record_decision(kept)
        else:
            claims, ends = self._accepted(record.submission.kind, verdict, record.id, moment)
            introduced = tuple(
                subject
                for subject in record.submission.subjects
                if self._wiki.subject(subject.id) is None
            )
            self._wiki.record_decision(kept, claims, ends, introduced)

        receipt = self._wiki.receipt(submission_id)

        assert receipt is not None

        return receipt

    def _accepted(
        self,
        declared: SubmissionKind | None,
        verdict: Verdict,
        submission_id: UUID,
        now: datetime,
    ) -> tuple[list[ClaimRecord], list[ClaimEnd]]:
        """Return the claims an acceptance keeps and the claims it ends.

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
    "WikiJudging",
    "WikiJudgingError",
    "evidence_digest",
    "times_seen",
]
