"""Tests that a reader is shown only what it works out from evidence it may see (ADR 0165).

Two people tell the wiki where the same person lives. What one says is filed
in that person's compartment, what the other says in their own. Each reader
sees the wiki as their own evidence makes it, and nothing of the other's:
not the claim, not the submission, not the subject's name, not a weight.
"""

from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest

from azathoth.context import Caller, LineageRun, LineageStep, StepLineage
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    EVERYONE_COMPARTMENT,
    CompartmentGrant,
    CompartmentGrants,
    Evidence,
    InMemoryCompartmentGrants,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    Lifetime,
    LifetimeBasis,
    LifetimeKind,
    Reader,
    RecordedEvidence,
    RunMemory,
    SQLiteCompartmentGrants,
    SQLiteRunMemory,
    SQLiteWikiRepository,
    Subject,
    Submission,
    SubmissionKind,
    Verdict,
    VerdictDecision,
    WikiAccess,
    WikiConflictError,
    WikiJudging,
    WikiRepository,
    WorkflowRevision,
    caller_compartment,
    evidence_digest,
    run_reader,
)
from azathoth.wiki import Claim as WikiClaim
from tests.wiki.test_wiki_shapes import GIVEN, JUDGE

PERSON = Subject(id=UUID("c1650000-0000-4000-8000-000000000701"), name="Brian")

ALICE = Caller(principal="Alice", authenticated=True)

BOB = Caller(principal="Bob", authenticated=True)

WORKFLOW = UUID("c1650000-0000-4000-8000-000000000702")

WEIGHER = WorkflowRevision(workflow_id=UUID("c1650000-0000-4000-8000-000000000703"), revision=1)

LATER = GIVEN + timedelta(hours=1)

TIMELESS = Lifetime(kind=LifetimeKind.DURABLE, basis=LifetimeBasis.STATED)


def step(
    caller: Caller | None,
    *,
    label: Sensitivity | None = None,
    run: int = 1,
) -> StepLineage:
    """Return a step of a production tree a caller started, under a label."""

    run_id = UUID(int=run)

    return StepLineage(
        step=LineageStep(workflow_id=WORKFLOW, run_id=run_id, step_id=UUID(int=99), attempt=1),
        depth=0,
        root=LineageRun(workflow_id=WORKFLOW, run_id=run_id),
        production=True,
        caller=caller,
        sensitivity=label,
    )


def says(
    where: str,
    *compartments: str,
    scope: str = "",
) -> Submission:
    """Return a submission saying where the person lives, filed in some compartments."""

    return Submission(
        claims=(
            WikiClaim(subject_id=PERSON.id, scope=scope, value={"lives": where}, lifetime=TIMELESS),
        ),
        evidence=(
            Evidence(
                source="someone",
                compartments=compartments,
                kind="said about someone else",
                content={"said": f"Brian lives in {where}."},
                given_at=GIVEN,
            ),
        ),
    )


@pytest.fixture(params=["memory", "sqlite"])
def stores(
    request: pytest.FixtureRequest,
    tmp_path: Path,
) -> Iterator[tuple[WikiRepository, RunMemory, CompartmentGrants]]:
    """Return a wiki that knows the person, the trees' memory and the grants."""

    if request.param == "memory":
        kept: tuple[WikiRepository, RunMemory, CompartmentGrants] = (
            InMemoryWikiRepository(),
            InMemoryRunMemory(),
            InMemoryCompartmentGrants(),
        )
    else:
        path = tmp_path / "azathoth.db"
        kept = (SQLiteWikiRepository(path), SQLiteRunMemory(path), SQLiteCompartmentGrants(path))

    kept[0].add_subject(PERSON)

    yield kept


def accept(
    wiki: WikiRepository,
    receipt_id: UUID,
    kind: SubmissionKind = SubmissionKind.NEW_FACT,
    at: datetime = GIVEN,
) -> None:
    """Accept a submission as the instance's judge."""

    WikiJudging(wiki).record_verdict(
        receipt_id,
        Verdict(decision=VerdictDecision.ACCEPT, kind=kind, judge=JUDGE),
        judge=JUDGE,
        now=at,
    )


# Who a run reads as


def test_a_run_reads_as_its_caller_with_their_grants_under_its_label() -> None:
    reader = run_reader(ALICE, frozenset({"family"}), Sensitivity.PUBLIC)

    assert reader.compartments == {EVERYONE_COMPARTMENT, "caller:Alice", "family"}
    assert reader.ceiling == Sensitivity.PUBLIC
    assert caller_compartment(ALICE) == "caller:Alice"
    assert run_reader(None, frozenset(), None).compartments == {EVERYONE_COMPARTMENT}
    assert run_reader(None, frozenset(), None).ceiling == Sensitivity.INTERNAL


def test_a_reader_sees_evidence_it_holds_a_compartment_of_and_may_be_given() -> None:
    def recorded(
        compartments: tuple[str, ...],
        label: Sensitivity | None = None,
    ) -> RecordedEvidence:
        (item,) = says("Brooklyn", *compartments).evidence

        return RecordedEvidence(evidence=item, recorded_at=GIVEN, sensitivity=label)

    alice = run_reader(ALICE, frozenset(), Sensitivity.INTERNAL)

    assert alice.sees(recorded(("caller:Alice",)))
    assert alice.sees(recorded((EVERYONE_COMPARTMENT,)))
    assert not alice.sees(recorded(("caller:Bob",)))
    assert not alice.sees(recorded((EVERYONE_COMPARTMENT,), Sensitivity.RESTRICTED))
    assert Reader.anyone().sees(recorded(("caller:Bob",), Sensitivity.RESTRICTED))
    assert Reader.anyone().view == ""
    assert alice.view != run_reader(BOB, frozenset(), Sensitivity.INTERNAL).view


# What each reader is shown


def test_each_reader_sees_the_wiki_as_their_own_evidence_makes_it(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    alices = access.submit(says("Brooklyn", caller_compartment(ALICE)), step=step(ALICE), now=GIVEN)
    accept(wiki, alices.submission_id)
    bobs = access.submit(says("Queens", caller_compartment(BOB)), step=step(BOB, run=2), now=LATER)

    alice = access.read(PERSON.id, step=step(ALICE), at=LATER)
    bob = access.read(PERSON.id, step=step(BOB, run=2), at=LATER)
    carol = access.read(PERSON.id, step=step(Caller(principal="Carol"), run=3), at=LATER)
    everyone = access.read(PERSON.id, step=None, at=LATER)

    assert alice.standing.claim is not None
    assert alice.standing.claim.claim.value == {"lives": "Brooklyn"}
    assert [record.id for record in alice.submissions] == [alices.submission_id]
    assert alice.subject == PERSON

    assert (bob.standing.claim, bob.history) == (None, ())
    assert [record.id for record in bob.submissions] == [bobs.submission_id]

    assert (carol.subject, carol.standing.claim, carol.history, carol.submissions) == (
        None,
        None,
        (),
        (),
    )
    assert len(everyone.submissions) == 2
    assert everyone.view == ""


def test_a_submission_shows_only_the_evidence_a_reader_may_see(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    both = Submission(
        claims=says("Brooklyn", EVERYONE_COMPARTMENT).claims,
        evidence=(
            *says("Brooklyn", caller_compartment(ALICE)).evidence,
            *says("Brooklyn", caller_compartment(BOB)).evidence,
        ),
    )
    access.submit(both, step=None, now=GIVEN)

    (shown,) = access.read(PERSON.id, step=step(ALICE), at=GIVEN).submissions

    assert [item.evidence.compartments for item in shown.evidence] == [("caller:Alice",)]
    assert shown.submission.evidence == (shown.evidence[0].evidence,)


def test_a_grant_lets_a_caller_read_a_compartment_until_it_is_revoked(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    access.submit(says("Brooklyn", "family"), step=None, now=GIVEN)
    grant = CompartmentGrant(principal="Alice", compartment="family", granted_at=GIVEN)

    assert access.read(PERSON.id, step=step(ALICE), at=GIVEN).submissions == ()

    assert grants.grant(grant) == grant
    assert grants.grant(grant.model_copy(update={"granted_at": LATER})) == grant
    assert len(access.read(PERSON.id, step=step(ALICE), at=GIVEN).submissions) == 1
    assert grants.grants("Alice") == (grant,) == grants.grants()

    grants.revoke("Alice", "family")

    assert access.read(PERSON.id, step=step(ALICE), at=GIVEN).submissions == ()

    with pytest.raises(WikiConflictError, match="holds no grant"):
        grants.revoke("Alice", "family")


def test_a_run_is_given_no_evidence_more_sensitive_than_its_label(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    access.submit(
        says("Brooklyn", EVERYONE_COMPARTMENT),
        step=step(ALICE, label=Sensitivity.RESTRICTED),
        now=GIVEN,
    )
    (record,) = wiki.submissions(PERSON.id)

    assert record.evidence[0].sensitivity == Sensitivity.RESTRICTED
    assert access.read(PERSON.id, step=step(ALICE, label=Sensitivity.INTERNAL)).submissions == ()
    assert (
        len(access.read(PERSON.id, step=step(ALICE, label=Sensitivity.RESTRICTED)).submissions) == 1
    )


def test_a_receipt_is_given_only_to_a_reader_who_may_see_the_submission(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    receipt = access.submit(says("Brooklyn", caller_compartment(ALICE)), step=step(ALICE))

    assert access.receipt(receipt.submission_id, step=step(ALICE)) == receipt
    assert access.receipt(receipt.submission_id, step=step(BOB, run=2)) is None
    assert access.receipt(receipt.submission_id, step=None) == receipt


# Weights for a narrower reader


def test_a_narrower_reader_is_weighed_on_the_evidence_it_may_see(
    stores: tuple[WikiRepository, RunMemory, CompartmentGrants],
) -> None:
    wiki, memory, grants = stores
    access = WikiAccess(wiki, memory, grants)
    both = Submission(
        claims=says("Brooklyn", EVERYONE_COMPARTMENT).claims,
        evidence=(
            *says("Brooklyn", caller_compartment(ALICE)).evidence,
            *says("Brooklyn", caller_compartment(BOB)).evidence,
        ),
    )
    accept(wiki, access.submit(both, step=None, now=GIVEN).submission_id)
    claim_id = wiki.history(PERSON.id)[0].record.id
    judging = WikiJudging(wiki)
    alice = access.reader(step(ALICE))

    everything = judging.claim_evidence(claim_id)
    hers = judging.claim_evidence(claim_id, alice)

    assert (len(everything), len(hers)) == (2, 1)

    kept = judging.record_weight(
        claim_id, 0.4, weigher=WEIGHER, evidence=evidence_digest(hers), reader=alice
    )

    assert judging.weight(claim_id, weigher=WEIGHER, reader=alice) == kept
    assert judging.weight(claim_id, weigher=WEIGHER) is None
    assert judging.weight(claim_id, weigher=WEIGHER, reader=access.reader(step(BOB, run=2))) is None
