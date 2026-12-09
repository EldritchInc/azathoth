"""Reading, submitting to and granting compartments of the wiki, through the service API (ADR 0165).

Read here, the wiki is read as `read_wiki_evidence` reads it: every
compartment, of any label. Each reading and receipt names the most
sensitive label of the evidence it shows, so a remote asks
`read_restricted` too when that is restricted. A submission made here is
made outside any run, as the instance's caller, and waits for the
instance's judge; `submit_wiki` makes one. A subject's page and a
topic are read the same way (ADR 0167). Granting a principal a
compartment, or revoking it, is `grant_wiki`. Naming the workflow that
judges the wiki, or weighs it, and the models its runs may use, is
`judge_wiki` (ADR 0168). `azathoth wiki` asks these, here or on a remote.
"""

from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from pydantic import ValidationError

from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.catalog import Models
from azathoth.api.errors import (
    ConflictError,
    InvalidArgumentError,
    InvalidAuthorError,
    ModelNotAuthorizedError,
    NotFoundError,
)
from azathoth.api.models import (
    WikiPage,
    WikiReceipt,
    WikiSubjectPage,
    WikiTopic,
    WikiWorkflowRole,
)
from azathoth.api.running import CallerAccess
from azathoth.context import Caller
from azathoth.persistence.repositories import Repositories
from azathoth.providers import ModelModality
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.wiki import (
    MAX_TOPIC_DEPTH,
    ClaimRecord,
    CompartmentGrant,
    Reader,
    Receipt,
    RecordedEvidence,
    Subject,
    Submission,
    WikiAccess,
    WikiConflictError,
    WikiRole,
    WikiSubmissionError,
    WikiWorkflowSetting,
    contract_violations,
    page_of,
    reached_members,
    reached_topics,
    render_summary,
)


class Wiki:
    """Read, submit to and grant compartments of an instance's wiki (ADR 0165)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        caller: CallerAccess,
        author: AuthorAccess,
        models: Models,
    ) -> None:
        """Keep the wiki in the database `repositories` opens; submit as `caller`.

        Grants, and the workflows named to judge and weigh, are recorded as
        made by `author`; `models` says which models the providers serve.
        """

        self._repositories = repositories
        self._caller = caller
        self._author = author
        self._models = models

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

    def page(
        self,
        subject_id: UUID,
        *,
        at: datetime | None = None,
    ) -> WikiSubjectPage:
        """Return a subject's page at `at`, now by default, as `azathoth wiki page` prints it.

        The page holds what stands for the subject in each scope, the
        subjects it links to and that link to it, its topics and, for a
        topic, its members, with a summary written from those claims alone.
        Every compartment is read, of any label.

        It is the `read_wiki_evidence` action, and for a page of restricted
        evidence the `read_restricted` action too (ADR 0167).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `at` names no time zone.
            NotFoundError: The wiki keeps nothing of the subject.
        """

        when = _moment(at)
        repositories = self._repositories()
        page = page_of(repositories.wiki, subject_id, reader=Reader.anyone(), at=when)
        shown = (*page.links, *page.backlinks, *page.topics, *page.members)

        if page.subject is None and not (page.claims or shown):
            raise NotFoundError(f"The wiki keeps nothing of subject {subject_id}.")

        claims = [standing.claim for standing in page.claims if standing.claim is not None]

        return WikiSubjectPage(
            page=page,
            summary=render_summary(page),
            sensitivity=_shown(repositories, (*claims, *(link.claim for link in shown))),
        )

    def topic(
        self,
        topic_id: UUID,
        *,
        depth: int = 1,
        at: datetime | None = None,
    ) -> WikiTopic:
        """Return the topics a subject is in and the subjects in it, as `azathoth wiki topic` does.

        Both are walked `depth` levels, each subject once, as what stands at
        `at`, now when it is not given. Every compartment is read, of any
        label.

        It is the `read_wiki_evidence` action, and for a topic of restricted
        evidence the `read_restricted` action too (ADR 0167).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `at` names no time zone, or `depth` is
                below 1 or above `MAX_TOPIC_DEPTH`.
            NotFoundError: The wiki keeps nothing of the subject.
        """

        if not 1 <= depth <= MAX_TOPIC_DEPTH:
            raise InvalidArgumentError(
                f"Topics are walked to a depth of 1 to {MAX_TOPIC_DEPTH}, not {depth}."
            )

        when = _moment(at)
        repositories = self._repositories()
        wiki = repositories.wiki
        reader = Reader.anyone()
        page = page_of(wiki, topic_id, reader=reader, at=when)

        if page.subject is None and not (page.claims or page.backlinks or page.members):
            raise NotFoundError(f"The wiki keeps nothing of subject {topic_id}.")

        topics = reached_topics(wiki, topic_id, reader=reader, at=when, depth=depth)
        members = reached_members(wiki, topic_id, reader=reader, at=when, depth=depth)

        return WikiTopic(
            subject_id=topic_id,
            subject=page.subject,
            at=when,
            topics=topics,
            members=members,
            sensitivity=_shown(repositories, (reached.via for reached in (*topics, *members))),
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

    def workflow(
        self,
        role: WikiRole,
    ) -> WikiWorkflowRole:
        """Return what the wiki names as its judge or weigher, as `azathoth wiki judge show` does.

        It says which revision of the named workflow is in production now,
        the one a run of it would be, and every naming and clearing before.

        It is the `read_wiki_evidence` action (ADR 0168).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return _role(self._repositories(), WikiRole(role))

    def set_workflow(
        self,
        role: WikiRole,
        workflow_id: UUID,
        *,
        judge_models: tuple[str, ...],
        decision_models: tuple[str, ...],
    ) -> WikiWorkflowRole:
        """Name the workflow that judges or weighs the wiki, and the models its runs may use.

        It names at least one judge model, a language model, and at least
        one decision model, each served now and authorized by the
        portfolio. The workflow's latest revision must fit the role: declare
        an input and an output schema that take what the role is given and
        allow every answer it may give, as `contract_violations` checks.
        Who names them, as the author the instance records, and when, are
        recorded; every earlier naming is kept.

        It is the `judge_wiki` action (ADR 0168).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: A kind of model is not named, a model is
                named twice or not by provider, a judge model is a decision
                model, or a decision model is not one.
            InvalidArgumentError: The workflow does not fit the role.
            NotFoundError: The instance holds no such workflow, or no
                configured provider serves a model.
            ModelNotAuthorizedError: The portfolio does not authorize a model.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        named = WikiRole(role)

        try:
            asked = WikiWorkflowSetting(
                role=named,
                workflow_id=workflow_id,
                judge_models=tuple(judge_models),
                decision_models=tuple(decision_models),
                set_by=_recorded_author(self._author),
                set_at=datetime.now(UTC),
            )
        except ValidationError as exc:
            raise InvalidArgumentError(_first_error(exc)) from exc

        repositories = self._repositories()
        specification = repositories.workflows.get(workflow_id)

        if specification is None:
            raise NotFoundError(f"Workflow {workflow_id} is not configured.")

        unfit = contract_violations(named, specification)

        if unfit:
            raise InvalidArgumentError(
                f"Workflow {workflow_id} does not fit a {named.value}: {'; '.join(unfit)}."
            )

        for identifier in (*asked.judge_models, *asked.decision_models):
            decides = ModelModality.DECISION.value in self._models.get(identifier).output_modalities

            if repositories.portfolio.get(identifier) is None:
                raise ModelNotAuthorizedError(f"Model {identifier!r} is not authorized.")

            if identifier in asked.judge_models and decides:
                raise InvalidArgumentError(
                    f"{identifier!r} is a decision model; a judge model is a language model."
                )

            if identifier in asked.decision_models and not decides:
                raise InvalidArgumentError(f"{identifier!r} is not a decision model.")

        repositories.wiki_workflows.record(asked)

        return _role(repositories, named)

    def clear_workflow(
        self,
        role: WikiRole,
    ) -> WikiWorkflowRole:
        """Name no workflow to judge or weigh the wiki; every naming before is kept.

        It is the `judge_wiki` action (ADR 0168).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The wiki names none.
        """

        named = WikiRole(role)
        repositories = self._repositories()

        if repositories.wiki_workflows.current(named) is None:
            raise NotFoundError(f"The wiki names no {named.value}.")

        repositories.wiki_workflows.record(
            WikiWorkflowSetting(
                role=named,
                workflow_id=None,
                set_by=_recorded_author(self._author),
                set_at=datetime.now(UTC),
            )
        )

        return _role(repositories, named)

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


def _recorded_author(
    author: AuthorAccess,
) -> str | None:
    """Return who the instance records as making a change, or None when it cannot tell."""

    try:
        return str(author())
    except InvalidAuthorError:
        return None


def _role(
    repositories: Repositories,
    role: WikiRole,
) -> WikiWorkflowRole:
    """Return what a role names now, the revision of its workflow in production, and its history."""

    workflows = repositories.wiki_workflows
    setting = workflows.current(role)
    state = (
        repositories.production_states.get(setting.workflow_id)
        if setting is not None and setting.workflow_id is not None
        else None
    )

    return WikiWorkflowRole(
        role=role,
        setting=setting,
        production_revision=state.specification_revision if state is not None else None,
        history=workflows.history(role),
    )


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


def _moment(
    at: datetime | None,
) -> datetime:
    """Return the moment to work a page out at: `at`, or now.

    Raises:
        InvalidArgumentError: `at` names no time zone.
    """

    if at is None:
        return datetime.now(UTC)

    if at.utcoffset() is None:
        raise InvalidArgumentError("A time to read the wiki at names its time zone.")

    return at


def _shown(
    repositories: Repositories,
    claims: Iterable[ClaimRecord],
) -> Sensitivity | None:
    """Return the most sensitive label of the evidence of the submissions that made some claims."""

    made = {claim.submission_id for claim in claims}
    records = (repositories.wiki.submission(submission_id) for submission_id in made)

    return _label(item for record in records if record is not None for item in record.evidence)


def _label(
    evidence: Iterable[RecordedEvidence],
) -> Sensitivity | None:
    """Return the most sensitive label of some evidence, or None when it is internal."""

    return stored_sensitivity(most_sensitive(item.sensitivity for item in evidence))


__all__ = [
    "Wiki",
]
