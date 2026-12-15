"""Contract tests for reading, submitting to and granting compartments of the wiki (ADR 0165).

Through the service API the wiki is read as `read_wiki_evidence` reads it:
every compartment, of any label, with the most sensitive label it shows,
so a remote asks `read_restricted` too when that is restricted. A
submission made here is made outside any run, as the instance's caller.
"""

from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from azathoth import api
from azathoth.api.wiki import _consistent
from azathoth.persistence.repositories import open_repositories
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    Claim,
    CompartmentGrant,
    ReceiptState,
    Subject,
    Submission,
    WikiJudging,
    WikiRepository,
    topic_scope,
)
from tests.wiki.test_wiki_shapes import JUDGE, SUBJECT, claim, evidence, verdict
from tests.wiki.test_wiki_storage import PARK, ROUTE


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


# Pages and topics


def linked(
    location: str,
    instance: api.Azathoth,
) -> None:
    """Keep the route, which passes the park and is in Commutes."""

    commutes = Subject(id=UUID("c1670000-0000-4000-8000-000000000301"), name="Commutes")
    made = instance.wiki.submit(
        Submission(
            subjects=(ROUTE, PARK, commutes),
            claims=(
                claim(),
                Claim(
                    subject_id=SUBJECT,
                    scope="passes",
                    value=True,
                    lifetime=claim().lifetime,
                    links_to=PARK.id,
                ),
                Claim(
                    subject_id=SUBJECT,
                    scope=topic_scope(commutes.id),
                    value=True,
                    lifetime=claim().lifetime,
                    links_to=commutes.id,
                ),
            ),
            evidence=(evidence(),),
        )
    )
    accept(location, made.receipt.submission_id)


def test_a_page_holds_its_claims_links_and_topics_with_a_summary(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)

    shown = instance.wiki.page(SUBJECT)
    park = instance.wiki.page(PARK.id)

    assert shown.page.subject == ROUTE
    assert [link.subject for link in shown.page.links] == [PARK]
    assert [topic.subject_id for topic in shown.page.topics] == [
        UUID("c1670000-0000-4000-8000-000000000301")
    ]
    assert shown.summary.splitlines()[0] == "The way home from NetCost"
    assert shown.sensitivity is None
    assert [link.subject for link in park.page.backlinks] == [ROUTE]


def test_a_topic_says_what_it_is_in_and_what_is_in_it(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)
    commutes = UUID("c1670000-0000-4000-8000-000000000301")

    topic = instance.wiki.topic(commutes, depth=2)

    assert topic.subject is not None and topic.subject.name == "Commutes"
    assert [member.subject for member in topic.members] == [ROUTE]
    assert topic.topics == ()
    assert topic.sensitivity is None


def test_a_page_or_topic_of_restricted_evidence_says_so(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)
    commutes = UUID("c1670000-0000-4000-8000-000000000301")
    told = instance.wiki.submit(
        Submission(
            claims=(claim(PARK.id),),
            evidence=(evidence(content={"said": "Open dawn to dusk."}),),
        ),
        sensitivity=Sensitivity.RESTRICTED,
    )
    accept(location, told.receipt.submission_id)

    assert instance.wiki.page(SUBJECT).sensitivity is None
    assert instance.wiki.page(PARK.id).sensitivity == Sensitivity.RESTRICTED
    assert instance.wiki.topic(commutes).sensitivity is None


def test_a_page_of_nothing_kept_is_not_found_and_a_topic_is_walked_one_to_eight_deep(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.NotFoundError, match="keeps nothing of subject"):
        instance.wiki.page(SUBJECT)

    with pytest.raises(api.InvalidArgumentError, match="depth"):
        instance.wiki.topic(SUBJECT, depth=9)


# Recalling


def test_a_recall_finds_subjects_by_name_with_their_pages_and_veracity(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)

    recalled = instance.wiki.recall(ROUTE.name.upper())
    (match,) = recalled.answer.matches

    assert match.subject == ROUTE
    assert [link.subject for link in match.page.links] == [PARK]
    assert len(match.veracity) == 3
    assert recalled.answer.revision == open_repositories(location).wiki.revision()
    assert recalled.sensitivity is None
    assert instance.wiki.recall("Coney Island").answer.matches == ()


def test_a_recall_of_restricted_evidence_says_so(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)
    told = instance.wiki.submit(
        Submission(
            claims=(claim(PARK.id),),
            evidence=(evidence(content={"said": "Open dawn to dusk."}),),
        ),
        sensitivity=Sensitivity.RESTRICTED,
    )
    accept(location, told.receipt.submission_id)

    assert instance.wiki.recall(PARK.name).sensitivity == Sensitivity.RESTRICTED
    assert instance.wiki.recall(ROUTE.name).sensitivity is None


def test_a_recall_asks_by_something_and_answers_with_1_to_50_subjects(
    instance: api.Azathoth,
) -> None:
    with pytest.raises(api.InvalidArgumentError, match="1 to 1000 characters"):
        instance.wiki.recall(" ")

    with pytest.raises(api.InvalidArgumentError, match="not 0"):
        instance.wiki.recall("Commutes", limit=0)


# The revision read


def test_a_reading_a_page_and_a_topic_each_say_the_revision_they_read(
    instance: api.Azathoth,
    location: str,
) -> None:
    linked(location, instance)
    revision = open_repositories(location).wiki.revision()
    commutes = UUID("c1670000-0000-4000-8000-000000000301")

    assert revision > 0
    assert instance.wiki.read(SUBJECT).revision == revision
    assert instance.wiki.page(SUBJECT).revision == revision
    assert instance.wiki.topic(commutes).revision == revision

    instance.wiki.submit(submission(content={"said": "Take Ocean Pkwy."}))

    assert instance.wiki.read(SUBJECT).revision == revision + 1


class Changing:
    """A wiki whose revision is raised each time it is asked, as by writes while it is read."""

    def __init__(
        self,
        settles: int | None = None,
    ) -> None:
        self.asked = 0
        self.settles = settles

    def revision(
        self,
    ) -> int:
        """Return a revision raised each time, until it settles."""

        self.asked += 1

        return self.asked if self.settles is None else min(self.asked, self.settles)


def test_a_reading_the_wiki_changed_under_is_made_again_at_one_revision() -> None:
    read: list[int] = []

    def reading(
        revision: int,
    ) -> int:
        read.append(revision)

        return revision

    assert _consistent(cast(WikiRepository, Changing(settles=3)), reading) == 3
    assert read == [1, 3]


def test_a_wiki_that_changes_every_time_it_is_read_is_a_conflict() -> None:
    with pytest.raises(api.ConflictError, match="changed each of the 5 times it was read"):
        _consistent(cast(WikiRepository, Changing()), lambda revision: revision)
