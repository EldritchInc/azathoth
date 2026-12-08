"""Contract tests for reading, submitting to and granting compartments of the wiki (ADR 0165).

Through the service API the wiki is read as `read_wiki_evidence` reads it:
every compartment, of any label, with the most sensitive label it shows,
so a remote asks `read_restricted` too when that is restricted. A
submission made here is made outside any run, as the instance's caller.
"""

from typing import Any
from uuid import UUID, uuid4

import pytest

from azathoth import api
from azathoth.persistence.repositories import open_repositories
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    CompartmentGrant,
    ReceiptState,
    Submission,
    WikiJudging,
)
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import ROUTE


def submission(
    **changes: Any,
) -> Submission:
    """Return a submission introducing the route, on evidence changed as asked."""

    return Submission(subjects=(ROUTE,), claims=(claim(),), evidence=(evidence(**changes),))


def accept(
    location: str,
    submission_id: UUID,
) -> None:
    """Accept a submission as the instance's judge would."""

    WikiJudging(open_repositories(location).wiki).record_verdict(
        submission_id, verdict(), judge=JUDGE
    )


# Submitting and reading


def test_a_submission_waits_and_what_stands_is_read_once_it_is_accepted(
    instance: api.Azathoth,
    location: str,
) -> None:
    submitted = instance.wiki.submit(submission())

    assert submitted.receipt.state == ReceiptState.WAITING
    assert instance.wiki.receipt(submitted.receipt.submission_id) == submitted

    waiting = instance.wiki.read(SUBJECT)

    assert waiting.subject == ROUTE
    assert waiting.standing.claim is None
    assert [record.id for record in waiting.submissions] == [submitted.receipt.submission_id]
    assert waiting.receipts == (submitted.receipt,)

    accept(location, submitted.receipt.submission_id)
    page = instance.wiki.read(SUBJECT)

    assert page.standing.claim is not None
    assert page.standing.claim.claim.value == {"route": "Neptune Ave"}
    assert [entry.record.id for entry in page.history] == [page.standing.claim.id]
    assert instance.wiki.receipt(submitted.receipt.submission_id).receipt.state == (
        ReceiptState.ACCEPTED
    )
    assert instance.wiki.subjects() == (ROUTE,)


def test_a_submission_may_be_sent_as_its_json_text(
    instance: api.Azathoth,
) -> None:
    submitted = instance.wiki.submit(submission().model_dump_json())

    assert submitted.receipt.state == ReceiptState.WAITING


@pytest.mark.parametrize(
    ("sent", "message"),
    [
        ("not json", "is not a submission"),
        ('{"claims": []}', "is not a submission"),
        (Submission(claims=(claim(),), evidence=(evidence(),)), "is not kept"),
    ],
)
def test_a_submission_the_wiki_cannot_keep_is_an_invalid_argument(
    instance: api.Azathoth,
    sent: Submission | str,
    message: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match=message):
        instance.wiki.submit(sent)


def test_evidence_from_the_caller_names_the_instances_author(
    location: str,
) -> None:
    with api.open(location, author="Eris") as instance:
        submitted = instance.wiki.submit(submission(source="Eris", source_is_caller=True))

        with pytest.raises(api.InvalidArgumentError, match="names 'Mallory'"):
            instance.wiki.submit(submission(source="Mallory", source_is_caller=True))

        (record,) = instance.wiki.read(SUBJECT).submissions

    assert record.id == submitted.receipt.submission_id
    assert not record.evidence[0].attested


def test_a_reading_names_the_most_sensitive_label_it_shows(
    instance: api.Azathoth,
) -> None:
    instance.wiki.submit(submission(), sensitivity=Sensitivity.RESTRICTED)

    assert instance.wiki.read(SUBJECT).sensitivity == Sensitivity.RESTRICTED
    assert instance.wiki.receipt(instance.wiki.read(SUBJECT).submissions[0].id).sensitivity == (
        Sensitivity.RESTRICTED
    )


def test_an_unlabelled_reading_names_no_label(
    instance: api.Azathoth,
) -> None:
    submitted = instance.wiki.submit(submission())

    assert instance.wiki.read(SUBJECT).sensitivity is None
    assert submitted.sensitivity is None


def test_what_the_wiki_does_not_keep_is_not_found(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="keeps nothing of subject"):
        instance.wiki.read(SUBJECT)

    with pytest.raises(api.NotFoundError, match="keeps no submission"):
        instance.wiki.receipt(uuid4())


# Grants


def test_a_grant_is_kept_once_with_who_made_it_until_it_is_revoked(
    location: str,
) -> None:
    with api.open(location, author="Eris") as instance:
        (granted,) = instance.wiki.grant("Alice", "family")
        again = instance.wiki.grant("Alice", "family")
        instance.wiki.grant("Bob", "work")

        assert isinstance(granted, CompartmentGrant)
        assert (granted.principal, granted.compartment, granted.granted_by) == (
            "Alice",
            "family",
            "Eris",
        )
        assert again == (granted,)
        assert [grant.principal for grant in instance.wiki.grants()] == ["Alice", "Bob"]
        assert instance.wiki.revoke("Alice", "family") == ()

        with pytest.raises(api.NotFoundError, match="holds no grant"):
            instance.wiki.revoke("Alice", "family")


@pytest.mark.parametrize(
    ("principal", "compartment"),
    [("", "family"), ("Alice", ""), ("two\nlines", "family"), ("Alice", "x" * 201)],
)
def test_a_grant_names_one_principal_and_one_compartment(
    instance: api.Azathoth,
    principal: str,
    compartment: str,
) -> None:
    with pytest.raises(api.InvalidArgumentError):
        instance.wiki.grant(principal, compartment)


def test_a_submission_made_again_says_how_often(
    instance: api.Azathoth,
) -> None:
    first = instance.wiki.submit(submission())
    again = instance.wiki.submit(submission())
    page = instance.wiki.read(SUBJECT)

    assert again.receipt.submission_id == first.receipt.submission_id
    assert (first.times_submitted, again.times_submitted) == (1, 2)
    assert instance.wiki.receipt(first.receipt.submission_id).times_submitted == 2
    assert page.submissions[0].times_submitted == 2
    assert page.submissions[0].evidence[0].seen.times == 2
