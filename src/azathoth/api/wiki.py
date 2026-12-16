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
`judge_wiki` (ADR 0169), and so is running the judge on what waits, or
the weigher on the claims due a weight; a remote asks `read_restricted` too
for a pass that would give its workflow restricted evidence. `azathoth
wiki` asks these, here or on a remote.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final, TypeVar
from uuid import UUID

from pydantic import ValidationError

from azathoth.api.authorship import AuthorAccess
from azathoth.api.browsing import RepositoriesAccess
from azathoth.api.catalog import Models
from azathoth.api.errors import BudgetExceededError as BudgetExceededApiError
from azathoth.api.errors import (
    ConflictError,
    InvalidArgumentError,
    InvalidAuthorError,
    ModelNotAuthorizedError,
    NotFoundError,
    ProviderConfigurationError,
    ProviderUnavailableError,
)
from azathoth.api.models import (
    WikiEmbeddingModel,
    WikiJudged,
    WikiJudgingPass,
    WikiPage,
    WikiRecall,
    WikiReceipt,
    WikiSubjectPage,
    WikiTopic,
    WikiWaiting,
    WikiWeighed,
    WikiWeighingPass,
    WikiWorkflowRole,
)
from azathoth.api.running import CallerAccess, Runs
from azathoth.budgets import BudgetExceededError
from azathoth.context import Caller, RunModels
from azathoth.persistence.repositories import Repositories
from azathoth.prompting import (
    PROMPT_SPECIFICATIONS,
    ContextDecisionStrategySpec,
    FixedModelSelection,
)
from azathoth.providers import ModelModality
from azathoth.sensitivity import Sensitivity, most_sensitive, stored_sensitivity
from azathoth.wiki import (
    MAX_TOPIC_DEPTH,
    ClaimHistory,
    ClaimRecord,
    CompartmentGrant,
    JudgeOutput,
    JudgeRevision,
    JudgingAttempt,
    JudgingAttemptOutcome,
    Reader,
    RecallAnswer,
    Receipt,
    RecordedEvidence,
    RoleModels,
    Subject,
    Submission,
    SubmissionRecord,
    UnderReview,
    WeighingAttempt,
    WeighOutput,
    WikiAccess,
    WikiConflictError,
    WikiEmbeddingSetting,
    WikiJudging,
    WikiJudgingError,
    WikiRepository,
    WikiRole,
    WikiSubmissionError,
    WikiWorkflowSetting,
    WorkflowRevision,
    contract_violations,
    evidence_digest,
    given_records,
    judge_input,
    judged_records,
    page_of,
    reached_members,
    reached_topics,
    recall,
    records_given,
    render_summary,
    times_seen,
    weigh_input,
    would_embed,
)
from azathoth.workflows import (
    PRODUCTION_RESULT_EMISSION,
    WorkflowSpecification,
    choose_distinct,
    usable_models,
)


class Wiki:
    """Read, submit to and grant compartments of an instance's wiki (ADR 0165)."""

    def __init__(
        self,
        repositories: RepositoriesAccess,
        caller: CallerAccess,
        author: AuthorAccess,
        models: Models,
        runs: Runs,
    ) -> None:
        """Keep the wiki in the database `repositories` opens; submit as `caller`.

        Grants, and the workflows named to judge and weigh, are recorded as
        made by `author`; `models` says which models the providers serve.
        """

        self._repositories = repositories
        self._caller = caller
        self._author = author
        self._models = models
        self._runs = runs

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
        introduces it. Its label is the most sensitive of the evidence it
        shows and of all its submissions' judges were given, since their
        verdicts' reasons rest on that (ADR 0169).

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

        def reading_at(
            revision: int,
        ) -> WikiPage:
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

            judging = WikiJudging(repositories.wiki)
            reviews = tuple(
                review
                for record in reading.submissions
                if (review := judging.review(record.id, reading.at)) is not None
            )

            weigher = _in_production(repositories, WikiRole.WEIGHER)

            return WikiPage(
                revision=revision,
                veracity=tuple(
                    judging.veracity(
                        entry.record.id, at=reading.at, weigher=weigher, reader=Reader.anyone()
                    )
                    for entry in reading.history
                ),
                subject=subject,
                scope=reading.scope,
                at=reading.at,
                standing=reading.standing,
                history=reading.history,
                submissions=reading.submissions,
                receipts=tuple(_receipt(repositories, record.id) for record in reading.submissions),
                under_review=reviews,
                sensitivity=_label(
                    item
                    for record in (
                        *(
                            judged
                            for shown in reading.submissions
                            for judged in (shown, *judged_records(repositories.wiki, shown.id))
                        ),
                        *(made for review in reviews for made in _reviewed(repositories, review)),
                    )
                    for item in record.evidence
                ),
            )

        return _consistent(repositories.wiki, reading_at)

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

        def page_at(
            revision: int,
        ) -> WikiSubjectPage:
            page = page_of(repositories.wiki, subject_id, reader=Reader.anyone(), at=when)
            shown = (*page.links, *page.backlinks, *page.topics, *page.members)

            if page.subject is None and not (page.claims or shown):
                raise NotFoundError(f"The wiki keeps nothing of subject {subject_id}.")

            claims = [standing.claim for standing in page.claims if standing.claim is not None]
            judging = WikiJudging(repositories.wiki)
            reviews = tuple(
                review
                for submission_id in dict.fromkeys(
                    claim.submission_id for claim in (*claims, *(link.claim for link in shown))
                )
                if (review := judging.review(submission_id, when)) is not None
            )

            weigher = _in_production(repositories, WikiRole.WEIGHER)

            return WikiSubjectPage(
                revision=revision,
                veracity=tuple(
                    judging.veracity(claim_id, at=when, weigher=weigher, reader=Reader.anyone())
                    for claim_id in dict.fromkeys(
                        claim.id for claim in (*claims, *(link.claim for link in shown))
                    )
                ),
                page=page,
                summary=render_summary(page),
                under_review=reviews,
                sensitivity=_shown(
                    repositories,
                    (*claims, *(link.claim for link in shown)),
                    tuple(made for review in reviews for made in _reviewed(repositories, review)),
                ),
            )

        return _consistent(repositories.wiki, page_at)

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

        def topic_at(
            revision: int,
        ) -> WikiTopic:
            page = page_of(wiki, topic_id, reader=reader, at=when)

            if page.subject is None and not (page.claims or page.backlinks or page.members):
                raise NotFoundError(f"The wiki keeps nothing of subject {topic_id}.")

            topics = reached_topics(wiki, topic_id, reader=reader, at=when, depth=depth)
            members = reached_members(wiki, topic_id, reader=reader, at=when, depth=depth)

            return WikiTopic(
                subject_id=topic_id,
                subject=page.subject,
                at=when,
                revision=revision,
                topics=topics,
                members=members,
                sensitivity=_shown(repositories, (reached.via for reached in (*topics, *members))),
            )

        return _consistent(wiki, topic_at)

    def recall(
        self,
        asked: str,
        *,
        limit: int = 10,
        at: datetime | None = None,
    ) -> WikiRecall:
        """Return what the wiki knows of what was asked, as `azathoth wiki recall` prints it.

        Each subject whose name or alias is what was asked is a match, those
        named so first. When none is, what was asked is a description,
        matched by the embedding model the wiki names, its vectors kept in
        `wiki_embeddings`, or by shared words when none is named or it could
        not be asked, which the answer's `searched` then says. Each match
        comes with its page and each claim's veracity at `at`, now when it
        is not given, its confidence the weigher in production's weight. At
        most `limit` are returned; the answer says whether it is complete.
        Every compartment is read, of any label, and the label is the most
        sensitive of the evidence of the claims shown (ADR 0170).

        It is the `read_wiki_evidence` action, for a recall of restricted
        evidence the `read_restricted` action too, and, since embeddings
        spend, when the recall would embed with the wiki's embedding model
        the `run_workflow` action too: when a model is named, nothing the
        reader may see is named as asked, and a text it would compare has
        no vector kept.

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `asked` is empty or too long, `limit` is
                below 1 or above `MAX_RECALLED`, or `at` names no time zone.
        """

        when = _moment(at)
        repositories = self._repositories()
        weigher = _in_production(repositories, WikiRole.WEIGHER)
        named = repositories.wiki_embeddings.current()
        embedder = (
            None
            if named is None or named.model is None
            else _ModelEmbedder(model=named.model, models=self._models)
        )

        def recalled(
            revision: int,
        ) -> WikiRecall:
            def answered(
                by: _ModelEmbedder | None,
            ) -> RecallAnswer:
                try:
                    return recall(
                        repositories.wiki,
                        asked,
                        reader=Reader.anyone(),
                        at=when,
                        weigher=weigher,
                        limit=limit,
                        embedder=by,
                        cache=repositories.wiki_embeddings,
                    )
                except ValueError as exc:
                    raise InvalidArgumentError(str(exc)) from exc

            if embedder is None:
                answer = answered(None)
            else:
                try:
                    answer = answered(embedder)
                except _EMBEDDING_FAILURES as exc:
                    fallen = answered(None)
                    answer = fallen.model_copy(
                        update={"searched": (*fallen.searched, f"not by {embedder.model}: {exc}")}
                    )

            return WikiRecall(
                answer=answer.model_copy(update={"revision": revision}),
                sensitivity=_shown(
                    repositories,
                    (
                        claim
                        for match in answer.matches
                        for claim in (
                            *(
                                standing.claim
                                for standing in match.page.claims
                                if standing.claim is not None
                            ),
                            *(
                                link.claim
                                for link in (
                                    *match.page.links,
                                    *match.page.topics,
                                    *match.page.members,
                                )
                            ),
                        )
                    ),
                ),
            )

        return _consistent(repositories.wiki, recalled)

    def _would_embed(
        self,
        asked: str,
        *,
        at: datetime | None = None,
    ) -> bool:
        """Return whether `recall` would ask the wiki's embedding model, embedding nothing.

        It would when a model is named, nothing is named or aliased as asked,
        and a text it would compare has no vector kept for the model. A
        remote tells from it, before a recall runs, whether to ask
        `run_workflow` too (ADR 0170); it is no call of the service API.

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `at` names no time zone.
        """

        when = _moment(at)
        repositories = self._repositories()
        named = repositories.wiki_embeddings.current()

        if named is None or named.model is None:
            return False

        return would_embed(
            repositories.wiki,
            asked,
            reader=Reader.anyone(),
            at=when,
            model=named.model,
            cache=repositories.wiki_embeddings,
        )

    def embedding(
        self,
    ) -> WikiEmbeddingModel:
        """Return the embedding model the wiki recalls descriptions with, and every naming.

        It is the `read_wiki_evidence` action (ADR 0170).

        Raises:
            InstanceClosedError: The instance was closed.
        """

        return _embedding(self._repositories())

    def set_embedding(
        self,
        model: str,
    ) -> WikiEmbeddingModel:
        """Name the embedding model the wiki recalls descriptions with.

        It must be an embedding model served now and authorized by the
        portfolio. Who names it, as the author the instance records, and
        when, are recorded; every earlier naming is kept.

        It is the `judge_wiki` action (ADR 0170).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: The model is not named by provider, or is
                not an embedding model.
            NotFoundError: No configured provider serves the model.
            ModelNotAuthorizedError: The portfolio does not authorize it.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        try:
            asked = WikiEmbeddingSetting(
                model=model, set_by=_recorded_author(self._author), set_at=datetime.now(UTC)
            )
        except ValidationError as exc:
            raise InvalidArgumentError(_first_error(exc)) from exc

        if ModelModality.EMBEDDINGS.value not in self._models.get(model).output_modalities:
            raise InvalidArgumentError(f"Model {model!r} is not an embedding model.")

        repositories = self._repositories()

        if repositories.portfolio.get(model) is None:
            raise ModelNotAuthorizedError(f"Model {model!r} is not authorized.")

        repositories.wiki_embeddings.record(asked)

        return _embedding(repositories)

    def clear_embedding(
        self,
    ) -> WikiEmbeddingModel:
        """Name no embedding model, so descriptions are recalled by shared words.

        Every naming before is kept, and so are the vectors.

        It is the `judge_wiki` action (ADR 0170).

        Raises:
            InstanceClosedError: The instance was closed.
            NotFoundError: The wiki names none.
        """

        repositories = self._repositories()

        if repositories.wiki_embeddings.current() is None:
            raise NotFoundError("The wiki names no embedding model.")

        repositories.wiki_embeddings.record(
            WikiEmbeddingSetting(
                model=None, set_by=_recorded_author(self._author), set_at=datetime.now(UTC)
            )
        )

        return _embedding(repositories)

    def receipt(
        self,
        submission_id: UUID,
        *,
        reasons: bool = True,
    ) -> WikiReceipt:
        """Return where a submission stands, as `azathoth wiki receipt` prints it.

        It lists the judge's runs on it that came to no verdict, each kept as
        an attempt (ADR 0169). Its verdict's reasons rest on everything its
        judge was given, so its label is the most sensitive of that evidence
        and of the submission's own; given `reasons=False`, its verdict is
        withheld, its decision and when are shown, and its label is the
        submission's own.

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

        judged = judged_records(repositories.wiki, submission_id) if reasons else ()
        review = WikiJudging(repositories.wiki).review(submission_id)
        reviewed = _reviewed(repositories, review) if reasons and review is not None else ()
        rejudging = repositories.wiki.rejudging(submission_id)

        return WikiReceipt(
            receipt=receipt if reasons else receipt.without_verdict(),
            sensitivity=_label(
                item for each in (record, *judged, *reviewed) for item in each.evidence
            ),
            times_submitted=record.times_submitted,
            attempts=repositories.wiki_judging_attempts.attempts(submission_id),
            under_review=review if reasons or review is None else review.withheld(),
            rejudges=None if rejudging is None else rejudging.rejudges,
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
        (ADR 0166), and what its judge decided, if it has, with the verdict
        withheld; `wiki.receipt` shows it (ADR 0169).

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
            receipt=receipt.without_verdict(),
            sensitivity=None if sensitivity is None else stored_sensitivity(sensitivity),
            times_submitted=record.times_submitted,
            attempts=repositories.wiki_judging_attempts.attempts(receipt.submission_id),
        )

    def workflow(
        self,
        role: WikiRole,
    ) -> WikiWorkflowRole:
        """Return what the wiki names as its judge or weigher, as `azathoth wiki judge show` does.

        It says which revision of the named workflow is in production now,
        the one a run of it would be, and every naming and clearing before.

        It is the `read_wiki_evidence` action (ADR 0169).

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
        Its steps that must differ must each be able to run on a model of
        their own from the role's models (ADR 0171), so a judge with an
        independent check names at least two judge models. Who names them,
        as the author the instance records, and when, are recorded; every
        earlier naming is kept.

        It is the `judge_wiki` action (ADR 0169).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: A kind of model is not named, a model is
                named twice or not by provider, a judge model is a decision
                model, or a decision model is not one.
            InvalidArgumentError: The workflow does not fit the role, or its
                steps that must differ cannot each have a model of their own.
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

        options = _role_options(specification, asked)

        if choose_distinct(specification, options, _itself) is None:
            raise InvalidArgumentError(
                f"Workflow {workflow_id}'s steps that must differ cannot each run on a model of "
                f"their own from the {named.value}'s models: "
                f"{usable_models(specification, options, _itself)}."
            )

        repositories.wiki_workflows.record(asked)

        return _role(repositories, named)

    def clear_workflow(
        self,
        role: WikiRole,
    ) -> WikiWorkflowRole:
        """Name no workflow to judge or weigh the wiki; every naming before is kept.

        It is the `judge_wiki` action (ADR 0169).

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

    def judge(
        self,
        *,
        limit: int | None = None,
        retry: bool = False,
    ) -> WikiJudgingPass:
        """Run the judge the wiki names on what waits, as `azathoth wiki judge run` does.

        Each waiting submission, oldest first, is given to one production run
        of the judge's production revision as a `JudgeInput`, labelled as
        the most sensitive of all the evidence it is given, and that run, and any it starts,
        may use only the models the judge's role names. An answer that is a
        verdict is kept with its run. A run that fails, or answers with no
        verdict, is kept as an attempt, and this judge revision does not try
        that submission again unless `retry` is given. A budget's refusal is
        kept too, ends the pass, and keeps nothing from being tried again.
        At most `limit` submissions are run, when it is given;
        `wiki.waiting` names those a pass would run.

        Once through, the pass makes again each submission whose verdict is
        broken, a claim it rested on having stopped standing, to be judged
        again by the next pass, as `WikiJudging.queue_rejudging` does. A
        verdict resting on a claim whose own submission waits to be judged
        again waits for it, so re-judging runs down in dependency order, one
        pass at a time.

        Each run is invoked under a key naming the submission, the judge
        revision and the attempt, so a pass stopped part way through resumes
        that run when it is run again.

        It is the `judge_wiki` action, and for a pass over restricted
        evidence the `read_restricted` action too (ADR 0169).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `limit` is below 1.
            NotFoundError: The wiki names no judge.
            ConflictError: The judge's workflow is not in production, its
                production revision does not fit a judge, or one of its steps
                asks a model the judge's role does not name.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        _limited(limit, WikiRole.JUDGE)
        repositories = self._repositories()
        setting = repositories.wiki_workflows.current(WikiRole.JUDGE)

        if setting is None or setting.workflow_id is None:
            raise NotFoundError("The wiki names no judge.")

        judge = _production_workflow(repositories, setting)
        models = RoleModels.of(setting)
        attempts = repositories.wiki_judging_attempts
        planned = _plan(repositories, judge, limit=limit, retry=retry)
        judged: list[WikiJudged] = []
        failed: list[JudgingAttempt] = []
        stopped: str | None = None

        for record, attempt in planned.next:
            outcome = self._run_judge(repositories, record, judge, models, attempt)

            if isinstance(outcome, WikiJudged):
                judged.append(outcome)

                continue

            failed.append(attempts.record(outcome))

            if outcome.outcome == JudgingAttemptOutcome.REFUSED:
                stopped = outcome.message

                break

        rejudging = WikiJudging(repositories.wiki).queue_rejudging(datetime.now(UTC))

        return WikiJudgingPass(
            judged=tuple(judged),
            failed=tuple(failed),
            skipped=planned.skipped,
            stopped=stopped,
            rejudging=rejudging,
            waiting=len(repositories.wiki.waiting()),
        )

    def waiting(
        self,
        *,
        role: WikiRole = WikiRole.JUDGE,
        limit: int | None = None,
        retry: bool = False,
    ) -> WikiWaiting:
        """Return what waits for the judge or weigher, as `azathoth wiki judge waiting` prints it.

        For the judge it names the submissions a pass of its production
        revision would run next, oldest first; for the weigher, the claims
        that stand and are due a weight, oldest first. At most `limit` are
        named next when it is given, and those that revision could not do
        before are skipped unless `retry` is given. It names the most
        sensitive label of all the evidence the workflow would be given.
        With no revision in production, every one waiting or due is next.
        Nothing is run.

        It is the `read_wiki_evidence` action, and for what waits of
        restricted evidence the `read_restricted` action too (ADR 0169).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `limit` is below 1.
        """

        _limited(limit, role)
        repositories = self._repositories()
        workflow = _in_production(repositories, role)
        now = datetime.now(UTC)

        if role == WikiRole.WEIGHER:
            due = _due(repositories, workflow, limit=limit, retry=retry, at=now)

            return WikiWaiting(
                role=role,
                workflow=workflow,
                next=tuple(claim.history.record.id for claim in due.next),
                skipped=due.skipped,
                waiting=due.due,
                sensitivity=_label(
                    item
                    for claim in due.next
                    for given in _weighed_records(repositories, claim.history, at=now)
                    for item in given.evidence
                ),
            )

        planned = _plan(repositories, workflow, limit=limit, retry=retry)

        return WikiWaiting(
            role=role,
            workflow=workflow,
            next=tuple(record.id for record, _ in planned.next),
            skipped=planned.skipped,
            waiting=planned.waiting,
            sensitivity=_label(
                item
                for record, _ in planned.next
                for given in records_given(repositories.wiki, record, at=now)
                for item in given.evidence
            ),
        )

    def weigh(
        self,
        *,
        limit: int | None = None,
        retry: bool = False,
    ) -> WikiWeighingPass:
        """Run the weigher the wiki names on the claims due a weight, as `wiki weigher run` does.

        A claim that stands is due a weight when the weigher's production
        revision has none of its evidence, or when that evidence has been
        seen twice as often as when it was weighed. Each, oldest first, is
        given to one production run of that revision as a `WeighInput`,
        labelled as the most sensitive of the evidence it is given, and that
        run, and any it starts, may use only the models the weigher's role
        names. Its weight is kept with its run, for every reader. A run that
        fails, or answers with no weight, is kept as an attempt, and this
        weigher revision does not try that claim again unless `retry` is
        given. A budget's refusal is kept too, ends the pass, and keeps
        nothing from being tried again. At most `limit` claims are run, when
        it is given; `wiki.waiting(role=WikiRole.WEIGHER)` names those a pass
        would run.

        Each run is invoked under a key naming the claim, the weigher
        revision, how often its evidence was seen, and the attempt, so a pass
        stopped part way through resumes that run when it is run again.

        It is the `judge_wiki` action, and for a weighing pass over
        restricted evidence the `read_restricted` action too (ADR 0169).

        Raises:
            InstanceClosedError: The instance was closed.
            InvalidArgumentError: `limit` is below 1.
            NotFoundError: The wiki names no weigher.
            ConflictError: The weigher's workflow is not in production, its
                production revision does not fit a weigher, or one of its
                steps asks a model the weigher's role does not name.
            ProviderConfigurationError: A provider is configured in a way
                that cannot be used.
            ProviderUnavailableError: A provider could not be asked.
        """

        _limited(limit, WikiRole.WEIGHER)
        repositories = self._repositories()
        setting = repositories.wiki_workflows.current(WikiRole.WEIGHER)

        if setting is None or setting.workflow_id is None:
            raise NotFoundError("The wiki names no weigher.")

        weigher = _production_workflow(repositories, setting)
        models = RoleModels.of(setting)
        attempts = repositories.wiki_weighing_attempts
        due = _due(repositories, weigher, limit=limit, retry=retry, at=datetime.now(UTC))
        weighed: list[WikiWeighed] = []
        failed: list[WeighingAttempt] = []
        stopped: str | None = None

        for claim in due.next:
            outcome = self._run_weigher(repositories, claim, weigher, models)

            if isinstance(outcome, WikiWeighed):
                weighed.append(outcome)

                continue

            failed.append(attempts.record(outcome))

            if outcome.outcome == JudgingAttemptOutcome.REFUSED:
                stopped = outcome.message

                break

        return WikiWeighingPass(
            weighed=tuple(weighed),
            failed=tuple(failed),
            skipped=due.skipped,
            stopped=stopped,
            due=_due(repositories, weigher, limit=None, retry=False, at=datetime.now(UTC)).due,
        )

    def _run_weigher(
        self,
        repositories: Repositories,
        claim: "_DueClaim",
        weigher: WorkflowRevision,
        models: RoleModels,
    ) -> WikiWeighed | WeighingAttempt:
        """Run the weigher on one claim; return its weight, or the attempt that came to none."""

        now = datetime.now(UTC)
        claim_id = claim.history.record.id
        given = weigh_input(repositories.wiki, claim_id, models, at=now)
        labels = [
            item.sensitivity
            for each in _weighed_records(repositories, claim.history, at=now)
            for item in each.evidence
            if item.sensitivity is not None
        ]
        outcome = self._runs._invoke(
            weigher.workflow_id,
            input=given.model_dump(mode="json"),
            sensitivity=most_sensitive(labels) if labels else None,
            idempotency_key=(
                f"wiki-weigh:{weigher.workflow_id}:{weigher.revision}:{claim_id}:"
                f"{claim.seen}:{claim.attempt}"
            ),
            models=RunModels(language=models.judge_models, decision=models.decision_models),
        )
        run_id = _run_of(repositories, outcome.invocation_id)

        def kept(kind: JudgingAttemptOutcome, message: str) -> WeighingAttempt:
            return WeighingAttempt(
                claim_id=claim_id,
                weigher=weigher,
                attempt=claim.attempt,
                outcome=kind,
                message=message,
                invocation_id=outcome.invocation_id,
                run_id=run_id,
                at=now,
            )

        if outcome.status != "succeeded":
            message = (
                outcome.error.message
                if outcome.error is not None
                else f"The weigher's invocation was {outcome.status}."
            )
            refused = run_id is not None and _refused_by_budget(repositories, run_id)

            return kept(
                JudgingAttemptOutcome.REFUSED if refused else JudgingAttemptOutcome.FAILED,
                message,
            )

        emitted = outcome.result if isinstance(outcome.result, dict) else {}

        try:
            answer = WeighOutput.model_validate(emitted.get(PRODUCTION_RESULT_EMISSION))
            WikiJudging(repositories.wiki).record_weight(
                claim_id,
                answer.weight,
                weigher=weigher,
                evidence=given.evidence_digest,
                run_id=run_id,
                now=now,
                seen=times_seen(given.evidence),
            )
        except ValidationError as exc:
            return kept(JudgingAttemptOutcome.UNFIT, _first_error(exc))
        except WikiJudgingError as exc:
            return kept(JudgingAttemptOutcome.UNFIT, str(exc))

        return WikiWeighed(claim_id=claim_id, run_id=run_id)

    def _run_judge(
        self,
        repositories: Repositories,
        record: SubmissionRecord,
        judge: JudgeRevision,
        models: RoleModels,
        attempt: int,
    ) -> WikiJudged | JudgingAttempt:
        """Run the judge on one submission; return its verdict, or the attempt that came to none."""

        now = datetime.now(UTC)
        given = judge_input(repositories.wiki, record.id, models, at=now)
        labels = [
            item.sensitivity
            for each in given_records(repositories.wiki, record, given.standing, given.earlier)
            for item in each.evidence
            if item.sensitivity is not None
        ]
        outcome = self._runs._invoke(
            judge.workflow_id,
            input=given.model_dump(mode="json"),
            sensitivity=most_sensitive(labels) if labels else None,
            idempotency_key=(
                f"wiki-judge:{judge.workflow_id}:{judge.revision}:{record.id}:{attempt}"
            ),
            models=RunModels(language=models.judge_models, decision=models.decision_models),
        )
        run_id = _run_of(repositories, outcome.invocation_id)

        def kept(kind: JudgingAttemptOutcome, message: str) -> JudgingAttempt:
            return JudgingAttempt(
                submission_id=record.id,
                judge=judge,
                attempt=attempt,
                outcome=kind,
                message=message,
                invocation_id=outcome.invocation_id,
                run_id=run_id,
                at=now,
            )

        if outcome.status != "succeeded":
            message = (
                outcome.error.message
                if outcome.error is not None
                else f"The judge's invocation was {outcome.status}."
            )
            refused = run_id is not None and _refused_by_budget(repositories, run_id)

            return kept(
                JudgingAttemptOutcome.REFUSED if refused else JudgingAttemptOutcome.FAILED,
                message,
            )

        emitted = outcome.result if isinstance(outcome.result, dict) else {}

        try:
            answer = emitted.get(PRODUCTION_RESULT_EMISSION)
            verdict = JudgeOutput.model_validate(answer).verdict(judge)
            WikiJudging(repositories.wiki).record_verdict(
                record.id, verdict, judge=judge, run_id=run_id, now=now
            )
        except ValidationError as exc:
            return kept(JudgingAttemptOutcome.UNFIT, _first_error(exc))
        except WikiJudgingError as exc:
            return kept(JudgingAttemptOutcome.UNFIT, str(exc))

        return WikiJudged(submission_id=record.id, decision=verdict.decision, run_id=run_id)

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

    return access_of(repositories)


def access_of(
    repositories: Repositories,
) -> WikiAccess:
    """Return what reaches the wiki of these repositories, its weigher the one in production."""

    return WikiAccess(
        repositories.wiki,
        repositories.run_memory,
        repositories.wiki_grants,
        weigher=lambda: _in_production(repositories, WikiRole.WEIGHER),
    )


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


def _embedding(
    repositories: Repositories,
) -> WikiEmbeddingModel:
    """Return the embedding model the wiki names now, and every naming."""

    embeddings = repositories.wiki_embeddings

    return WikiEmbeddingModel(setting=embeddings.current(), history=embeddings.history())


@dataclass(frozen=True)
class _ModelEmbedder:
    """An embedding model a recall asks through the instance's providers, as `models.embed` does.

    What it spends is written to the spend ledger, and budgets apply.
    """

    model: str
    models: Models

    def embed(
        self,
        texts: tuple[str, ...],
    ) -> tuple[tuple[float, ...], ...]:
        """Return one vector per text, in their order."""

        return self.models.embed(self.model, texts).vectors


_EMBEDDING_FAILURES: Final = (
    BudgetExceededApiError,
    InvalidArgumentError,
    NotFoundError,
    ProviderConfigurationError,
    ProviderUnavailableError,
)
"""Why a recall could not ask its embedding model, and fell back to shared words."""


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


@dataclass(frozen=True)
class _Plan:
    """What a pass of one judge revision would run next, and what it would skip."""

    next: tuple[tuple[SubmissionRecord, int], ...]
    """Each submission it would run, oldest first, with which attempt of that revision it is."""

    skipped: tuple[UUID, ...]
    """Submissions that revision could not judge before, not tried again."""

    waiting: int
    """How many submissions wait."""


def _limited(
    limit: int | None,
    role: WikiRole,
) -> None:
    """Refuse a pass of fewer than one submission, or for the weigher one claim.

    Raises:
        InvalidArgumentError: `limit` is below 1.
    """

    if limit is not None and limit < 1:
        if role == WikiRole.WEIGHER:
            raise InvalidArgumentError(f"A pass weighs at least 1 claim, not {limit}.")

        raise InvalidArgumentError(f"A pass judges at least 1 submission, not {limit}.")


def _plan(
    repositories: Repositories,
    judge: JudgeRevision | None,
    *,
    limit: int | None,
    retry: bool,
) -> _Plan:
    """Return what a pass of a judge revision would run next, and skip, of what waits.

    A submission that revision could not judge before is skipped unless
    `retry` is given; with no judge revision, nothing is.
    """

    attempts = repositories.wiki_judging_attempts
    waiting = repositories.wiki.waiting()
    planned: list[tuple[SubmissionRecord, int]] = []
    skipped: list[UUID] = []

    for record in waiting:
        if limit is not None and len(planned) >= limit:
            break

        earlier = (
            [kept for kept in attempts.attempts(record.id) if kept.judge == judge]
            if judge is not None
            else []
        )

        if judge is not None and not retry and any(kept.blocks(judge) for kept in earlier):
            skipped.append(record.id)

            continue

        planned.append((record, len(earlier) + 1))

    return _Plan(next=tuple(planned), skipped=tuple(skipped), waiting=len(waiting))


@dataclass(frozen=True)
class _DueClaim:
    """A claim due a weight, and what a weigher revision would run on it."""

    history: ClaimHistory
    """The claim, as it stands."""

    seen: int
    """How often its evidence has been seen, every item's sightings added."""

    attempt: int
    """Which attempt of that weigher revision it would be."""


@dataclass(frozen=True)
class _Due:
    """The claims a pass of one weigher revision would weigh next, and what it would skip."""

    next: tuple[_DueClaim, ...]
    skipped: tuple[UUID, ...]
    due: int
    """How many claims are due a weight, those skipped included."""


def _due(
    repositories: Repositories,
    weigher: WorkflowRevision | None,
    *,
    limit: int | None,
    retry: bool,
    at: datetime,
) -> _Due:
    """Return the claims standing at a moment that a weigher revision would weigh next.

    A claim is due when that revision kept no weight of its evidence as it
    is, for every reader, or when its evidence has been seen twice as often
    as when weighed; one it could not weigh before is skipped unless `retry`
    is given. With no weigher revision, every claim that stands is due.
    """

    wiki = repositories.wiki
    judging = WikiJudging(wiki)
    attempts = repositories.wiki_weighing_attempts
    standing = sorted(
        (
            history
            for subject in wiki.subjects()
            for history in wiki.history(subject.id)
            if history.stands_at(at)
        ),
        key=lambda history: (history.record.accepted_at, str(history.record.id)),
    )
    planned: list[_DueClaim] = []
    skipped: list[UUID] = []
    due = 0

    for history in standing:
        claim_id = history.record.id
        evidence = judging.claim_evidence(claim_id)
        seen = times_seen(evidence)

        if weigher is not None:
            digest = evidence_digest(evidence)
            kept = next(
                (
                    weight
                    for weight in reversed(wiki.weights(claim_id))
                    if (weight.evidence_digest, weight.weigher, weight.view)
                    == (digest, weigher, "")
                ),
                None,
            )

            if kept is not None and (kept.seen is None or seen < 2 * kept.seen):
                continue

        due += 1
        earlier = (
            [made for made in attempts.attempts(claim_id) if made.weigher == weigher]
            if weigher is not None
            else []
        )

        if weigher is not None and not retry and any(made.blocks(weigher) for made in earlier):
            skipped.append(claim_id)

            continue

        if limit is None or len(planned) < limit:
            planned.append(_DueClaim(history=history, seen=seen, attempt=len(earlier) + 1))

    return _Due(next=tuple(planned), skipped=tuple(skipped), due=due)


def _weighed_records(
    repositories: Repositories,
    history: ClaimHistory,
    *,
    at: datetime,
) -> tuple[SubmissionRecord, ...]:
    """Return every submission whose evidence a weigher of a claim is given at a moment.

    They are the claim's own and those that made what stands in its scope.
    """

    wiki = repositories.wiki
    claim = history.record
    stood = wiki.standing(claim.claim.subject_id, claim.claim.scope, at)
    given: dict[UUID, SubmissionRecord] = {}

    for made in (claim, stood.base, stood.overlay):
        if made is not None and made.submission_id not in given:
            record = wiki.submission(made.submission_id)

            if record is not None:
                given[record.id] = record

    return tuple(given.values())


_READ_TRIES: Final = 5
"""How often a reading is tried again when the wiki changes while it is read."""


_Read = TypeVar("_Read")


def _consistent(
    wiki: WikiRepository,
    read: Callable[[int], _Read],
) -> _Read:
    """Return a reading made while the wiki stayed at one revision, saying which.

    The revision is read before and after; when the wiki changed between
    them, the reading is made again.

    Raises:
        ConflictError: The wiki changed each time it was read.
    """

    for _ in range(_READ_TRIES):
        revision = wiki.revision()
        made = read(revision)

        if wiki.revision() == revision:
            return made

    raise ConflictError(
        f"The wiki changed each of the {_READ_TRIES} times it was read; read it again."
    )


def _reviewed(
    repositories: Repositories,
    review: UnderReview,
) -> tuple[SubmissionRecord, ...]:
    """Return the submissions whose evidence why a submission is under review rests on.

    They made the claim whose end broke its verdict, and that ended it.
    """

    end = review.broken_by

    if end is None:
        return ()

    wiki = repositories.wiki
    named: dict[UUID, None] = {}
    ended = wiki.claim(end.claim_id)

    if ended is not None:
        named[ended.record.submission_id] = None

    if end.by is not None:
        ender = wiki.claim(end.by)
        named[end.by if ender is None else ender.record.submission_id] = None

    return tuple(made for each in named if (made := wiki.submission(each)) is not None)


def _in_production(
    repositories: Repositories,
    role: WikiRole,
) -> WorkflowRevision | None:
    """Return the revision of a role's workflow in production, or None when there is none."""

    setting = repositories.wiki_workflows.current(role)

    if setting is None or setting.workflow_id is None:
        return None

    state = repositories.production_states.get(setting.workflow_id)

    if state is None or state.specification_revision is None:
        return None

    return WorkflowRevision(workflow_id=setting.workflow_id, revision=state.specification_revision)


def _role_options(
    specification: WorkflowSpecification,
    setting: WikiWorkflowSetting,
) -> dict[UUID, tuple[str, ...]]:
    """Return the models each step that asks one may run on in its role's runs.

    A step naming a fixed model runs on it; any other runs on one of the
    role's judge models, or decision models for a decision step (ADR 0169).
    """

    options: dict[UUID, tuple[str, ...]] = {}

    for step in specification.steps:
        specification_of_step = step.specification

        if not isinstance(specification_of_step, PROMPT_SPECIFICATIONS):
            continue

        selection = specification_of_step.model_selection

        if isinstance(selection, FixedModelSelection):
            options[step.id] = (selection.identifier,)
        elif isinstance(specification_of_step, ContextDecisionStrategySpec):
            options[step.id] = setting.decision_models
        else:
            options[step.id] = setting.judge_models

    return options


def _itself(
    identifier: str,
) -> str:
    """Return a model's identifier, which names the model it runs on."""

    return identifier


def _production_workflow(
    repositories: Repositories,
    setting: WikiWorkflowSetting,
) -> WorkflowRevision:
    """Return a role's revision in production, once it fits and asks only its role's models.

    Raises:
        ConflictError: It is not in production, does not fit its role, or
            one of its steps asks a model the role does not name.
    """

    workflow_id = setting.workflow_id
    role = setting.role.value

    assert workflow_id is not None

    state = repositories.production_states.get(workflow_id)

    if state is None or state.specification_revision is None:
        raise ConflictError(f"{role.capitalize()} workflow {workflow_id} is not in production.")

    revision = state.specification_revision
    unfit = contract_violations(setting.role, state.specification)

    if unfit:
        raise ConflictError(
            f"{role.capitalize()} revision {revision} of workflow {workflow_id} does not fit "
            f"a {role}: {'; '.join(unfit)}."
        )

    substitutes = {
        substitution.step_id: substitution.substitutes for substitution in state.model_substitutions
    }

    for step in state.specification.steps:
        specification = step.specification

        if not isinstance(specification, PROMPT_SPECIFICATIONS):
            continue

        decides = isinstance(specification, ContextDecisionStrategySpec)
        named = setting.decision_models if decides else setting.judge_models
        asked = (specification.model_selection, *substitutes.get(step.id, ()))

        for selection in asked:
            if isinstance(selection, FixedModelSelection) and selection.identifier not in named:
                raise ConflictError(
                    f"{role.capitalize()} revision {revision} of workflow {workflow_id} asks "
                    f"{selection.identifier}, which the {role}'s models do not name."
                )

    return WorkflowRevision(workflow_id=workflow_id, revision=revision)


def _run_of(
    repositories: Repositories,
    invocation_id: UUID | None,
) -> UUID | None:
    """Return the run an invocation started, or None when it started none."""

    if invocation_id is None:
        return None

    association = repositories.invocation_runs.get(invocation_id)

    return association.run_id if association is not None else None


def _refused_by_budget(
    repositories: Repositories,
    run_id: UUID,
) -> bool:
    """Return whether a budget refused one of a run's steps."""

    run = repositories.runs.get(run_id)

    return run is not None and any(
        attempt.failure is not None
        and attempt.failure.exception_type == BudgetExceededError.__name__
        for step in run.steps
        for attempt in step.attempts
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
    """Return what a validation error found first, in one line, as the wiki says it."""

    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    said = str(first["msg"]).splitlines()[0].removeprefix("Value error, ")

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
    also: tuple[SubmissionRecord, ...] = (),
) -> Sensitivity | None:
    """Return the most sensitive label of the evidence of the submissions that made some claims.

    The evidence of the submissions in `also` counts too.
    """

    made = {claim.submission_id for claim in claims}
    records = (repositories.wiki.submission(submission_id) for submission_id in made)

    return _label(
        item for record in (*records, *also) if record is not None for item in record.evidence
    )


def _label(
    evidence: Iterable[RecordedEvidence],
) -> Sensitivity | None:
    """Return the most sensitive label of some evidence, or None when it is internal."""

    return stored_sensitivity(most_sensitive(item.sensitivity for item in evidence))


__all__ = [
    "Wiki",
    "access_of",
]
