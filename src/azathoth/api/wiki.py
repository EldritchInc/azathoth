"""Reading, submitting to and granting compartments of the wiki, through the service API (ADR 0165).

Read here, the wiki is read as `read_wiki_evidence` reads it: every
compartment, of any label. Each reading and receipt names the most
sensitive label of the evidence it shows, so a remote asks
`read_restricted` too when that is restricted. A submission made here is
made outside any run, as the instance's caller, and waits for the
instance's judge; `submit_wiki` makes one. Granting a principal a
compartment, or revoking it, is `grant_wiki`. `azathoth wiki` asks these,
here or on a remote.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError

from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.errors import (
    ConflictError,
    InvalidArgumentError,
    InvalidAuthorError,
    NotFoundError,
)
from azathoth.api.models import WikiPage, WikiReceipt
from azathoth.api.running import CallerAccess
from azathoth.context import Caller
from azathoth.persistence.repositories import Repositories
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.wiki import (
    CompartmentGrant,
    Reader,
    Receipt,
    RecordedEvidence,
    Subject,
    Submission,
    WikiAccess,
    WikiConflictError,
    WikiSubmissionError,
)


class Wiki:
    """Read, submit to and grant compartments of an instance's wiki (ADR 0165)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        caller: CallerAccess,
        author: AuthorAccess,
    ) -> None:
        """Keep the wiki in the database `repositories` opens; submit as `caller`.

        Grants are recorded as made by `author`.
        """

        self._repositories = repositories
        self._caller = caller
        self._author = author

    def subjects(
        self,
    ) -> tuple[Subject, ...]:
        """Return every subject the wiki keeps, by name, as `azathoth wiki subjects` lists them.

        It is the `read_wiki_evidence` action (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        kept = self._repositories().wiki.subjects()

        return tuple(sorted(kept, key=lambda subject: (subject.name.casefold(), str(subject.id))))

    def read(
        self,
        subject_id: UUID,
        *,
        scope: str = "",
        at: datetime | None = None,
    ) -> WikiPage:
        """Return what stands for a subject and scope, its claims' history and its submissions.

        What stands is worked out at `at`, now when it is not given, as
        `azathoth wiki show` prints it. Every compartment is read, of any
        label. A subject not yet kept is named as a waiting submission
        introduces it.

        It is the `read_wiki_evidence` action, and for a reading of
        restricted evidence the `read_restricted` action too (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `at` names no time zone.
            NotFoundError: The wiki keeps nothing of the subject.
        """

        if at is not None and at.utcoffset() is None:
            raise InvalidArgumentError("A time to read the wiki at names its time zone.")

        repositories = self._repositories()
        reading = _access(repositories).read(
            subject_id, scope=scope, step=None, reader=Reader.anyone(), at=at
        )

        subject = reading.subject or next(
            (
                introduced
                for record in reading.submissions
                for introduced in record.submission.subjects
                if introduced.id == subject_id
            ),
            None,
        )

        if subject is None:
            raise NotFoundError(f"The wiki keeps nothing of subject {subject_id}.")

        return WikiPage(
            subject=subject,
            scope=reading.scope,
            at=reading.at,
            standing=reading.standing,
            history=reading.history,
            submissions=reading.submissions,
            receipts=tuple(_receipt(repositories, record.id) for record in reading.submissions),
            sensitivity=_label(item for record in reading.submissions for item in record.evidence),
        )

    def receipt(
        self,
        submission_id: UUID,
    ) -> WikiReceipt:
        """Return where a submission stands, as `azathoth wiki receipt` prints it.

        It is the `read_wiki_evidence` action, and for a receipt of
        restricted evidence the `read_restricted` action too (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The wiki keeps no submission of this ID.
        """

        repositories = self._repositories()
        record = repositories.wiki.submission(submission_id)
        receipt = repositories.wiki.receipt(submission_id)

        if record is None or receipt is None:
            raise NotFoundError(f"The wiki keeps no submission {submission_id}.")

        return WikiReceipt(
            receipt=receipt,
            sensitivity=_label(record.evidence),
            times_submitted=record.times_submitted,
        )

    def submit(
        self,
        submission: Submission | str,
        *,
        sensitivity: Sensitivity | None = None,
    ) -> WikiReceipt:
        """Submit claims and their evidence to the wiki, as `azathoth wiki submit` does.

        The submission is made outside any run, as the instance's caller,
        and its evidence labelled `sensitivity`. It may be given as its JSON
        text. It waits for the instance's judge. The same submission made
        again is kept once, and its receipt says how often it was made
        (ADR 0166).

        It is the `submit_wiki` action (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The text is not a submission, a claim
                names a subject neither kept nor introduced, a subject it
                introduces is already kept, or evidence says its source is
                the caller and names someone else.
        """

        if isinstance(submission, str):
            try:
                submission = Submission.model_validate_json(submission)
            except ValidationError as exc:
                raise InvalidArgumentError(
                    f"The text is not a submission: {_first_error(exc)}"
                ) from exc

        repositories = self._repositories()

        try:
            receipt = _access(repositories).submit(
                submission, step=None, caller=self._caller(), sensitivity=sensitivity
            )
        except WikiSubmissionError as exc:
            raise InvalidArgumentError(str(exc)) from exc

        record = repositories.wiki.submission(receipt.submission_id)

        assert record is not None, "A submission the wiki answered for is kept."

        return WikiReceipt(
            receipt=receipt,
            sensitivity=None if sensitivity is None else stored_sensitivity(sensitivity),
            times_submitted=record.times_submitted,
        )

    def grants(
        self,
        principal: str | None = None,
    ) -> tuple[CompartmentGrant, ...]:
        """Return the compartments granted one principal, or every principal.

        By principal and compartment, as `azathoth wiki grants` lists them.

        It is the `read_wiki_evidence` action (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return self._repositories().wiki_grants.grants(principal)

    def grant(
        self,
        principal: str,
        compartment: str,
    ) -> tuple[CompartmentGrant, ...]:
        """Grant a principal a compartment; return the compartments they now hold.

        A run a principal starts reads what is filed in the compartments
        granted them. A grant already held is kept as it was. Who grants
        it, as the author the instance records, and when, are recorded.

        It is the `grant_wiki` action (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The principal or compartment is blank, or
                too long, or the principal is more than one line.
            ConflictError: The same grant was being made at the same time.
        """

        _principal(principal)

        try:
            author: str | None = str(self._author())
        except InvalidAuthorError:
            author = None

        try:
            asked = CompartmentGrant(
                principal=principal,
                compartment=compartment,
                granted_by=author,
                granted_at=datetime.now(UTC),
            )
        except ValidationError as exc:
            raise InvalidArgumentError(
                f"{compartment!r} is not a compartment: {_first_error(exc)}"
            ) from exc

        grants = self._repositories().wiki_grants

        try:
            grants.grant(asked)
        except WikiConflictError as exc:
            raise ConflictError(str(exc)) from exc

        return grants.grants(principal)

    def revoke(
        self,
        principal: str,
        compartment: str,
    ) -> tuple[CompartmentGrant, ...]:
        """Revoke a compartment granted a principal; return the compartments they still hold.

        It is the `grant_wiki` action (ADR 0165).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The principal is blank or more than one line.
            NotFoundError: The principal holds no such grant.
        """

        _principal(principal)
        grants = self._repositories().wiki_grants

        try:
            grants.revoke(principal, compartment)
        except WikiConflictError as exc:
            raise NotFoundError(str(exc)) from exc

        return grants.grants(principal)


def _access(
    repositories: Repositories,
) -> WikiAccess:
    """Return the wiki the repositories keep, with the trees' memory and the grants."""

    return WikiAccess(repositories.wiki, repositories.run_memory, repositories.wiki_grants)


def _receipt(
    repositories: Repositories,
    submission_id: UUID,
) -> Receipt:
    """Return where a submission the wiki keeps stands."""

    receipt = repositories.wiki.receipt(submission_id)

    assert receipt is not None, "A submission the wiki keeps has a receipt."

    return receipt


def _principal(
    principal: str,
) -> None:
    """Refuse a principal no caller could be.

    Raises:
        InvalidArgumentError: The principal is blank, too long or more than one line.
    """

    try:
        Caller(principal=principal)
    except ValidationError as exc:
        raise InvalidArgumentError(
            f"{principal!r} is not a principal: {_first_error(exc)}"
        ) from exc


def _first_error(
    error: ValidationError,
) -> str:
    """Return what a validation error found first, in one line."""

    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    said = str(first["msg"]).splitlines()[0]

    return f"{where}: {said}" if where else said


def _label(
    evidence: Iterable[RecordedEvidence],
) -> Sensitivity | None:
    """Return the most sensitive label of some evidence, or None when it is internal."""

    return stored_sensitivity(most_sensitive(item.sensitivity for item in evidence))


__all__ = [
    "Wiki",
]
