"""Read, submit to and grant compartments of the wiki from the command line (ADR 0165).

`azathoth wiki subjects`, `show`, `page`, `topic`, `history`,
`submissions` and `receipt` read the wiki in every compartment, of any
label; `submit` submits claims
and their evidence outside any run, to wait for the instance's judge; and
`grants`, `grant` and `revoke` list and change the compartments each
principal's runs read. `judge run` runs the judge the wiki names on what
waits, `weigher run` the weigher on the claims due a weight, and `waiting`
says what either would run (ADR 0169). `recall` finds subjects by a name
or a description, and `embedding show`, `set` and `clear` name the model it
recalls descriptions with (ADR 0170). Each asks the service API's `wiki`,
here or on a remote.
"""

import json
import sys
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final, TypeVar
from uuid import UUID

from pydantic import JsonValue

from azathoth import api
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.dispatching.wiki import WikiHandlers
from azathoth.cli.service import service_instance
from azathoth.sensitivity import Sensitivity
from azathoth.wiki import (
    ClaimHistory,
    ClaimRecord,
    CompartmentGrant,
    JudgingAttempt,
    Lifetime,
    LifetimeKind,
    Matched,
    ReachedSubject,
    RecallMatch,
    RecallMethod,
    Receipt,
    ReceiptState,
    ReviewState,
    UnderReview,
    Veracity,
    VerdictDecision,
    WeighingAttempt,
    WikiEmbeddingSetting,
    WikiRole,
    WorkflowRevision,
    render_summary,
)

_VERDICTS: Final = {
    VerdictDecision.ACCEPT: "accepted",
    VerdictDecision.REJECT: "rejected",
    VerdictDecision.INSUFFICIENT: "found insufficient",
}
"""How a judging pass says what its judge decided of a submission."""

T = TypeVar("T")


def _asked(
    ask: Callable[[api.Wiki], T],
) -> T | None:
    """Ask the wiki, here or on a remote; print why it refused and return None when it did."""

    try:
        return ask(service_instance(CliRuntimeConfiguration.from_environment()).wiki)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return None


def _value(
    value: JsonValue,
) -> str:
    """Return a claim's value as one line of JSON."""

    return json.dumps(value, ensure_ascii=False)


def _lifetime(
    lifetime: Lifetime,
) -> str:
    """Return how long a claim lives, and whether its source said so."""

    if lifetime.kind == LifetimeKind.SHORT_LIVED and lifetime.until is not None:
        lasts = f"short-lived until {lifetime.until.isoformat()}"
    else:
        lasts = lifetime.kind.value

    return f"{lasts} ({lifetime.basis.value})"


def _claim(
    record: ClaimRecord,
    page: api.WikiPage,
) -> str:
    """Return a claim's kind, when it was accepted, how long it lives, and how often made."""

    said = (
        f"{record.kind.value}, accepted {record.accepted_at.isoformat()}, "
        f"{_lifetime(record.claim.lifetime)}"
    )
    made = next(
        (
            submission.times_submitted
            for submission in page.submissions
            if submission.id == record.submission_id
        ),
        1,
    )

    return said if made == 1 else f"{said}, made {made} times"


def _states(
    receipts: tuple[Receipt, ...],
) -> str:
    """Return how many submissions are in each state, in the order states are listed."""

    counted = Counter(receipt.state for receipt in receipts)

    if not counted:
        return "none"

    return ", ".join(f"{counted[state]} {state.value}" for state in ReceiptState if counted[state])


def _why(
    review: UnderReview,
) -> str:
    """Return why a submission is under review, in one line."""

    end = review.broken_by
    rested = (
        ""
        if end is None
        else f"its verdict rested on claim {end.claim_id}, {end.kind.value} "
        f"{end.ended_at.isoformat()}"
    )

    if review.state == ReviewState.BROKEN:
        said = "waiting to be judged again"
    elif review.state == ReviewState.REJUDGING:
        said = f"being judged again as {review.rejudging}"
    else:
        missing = f": {'; '.join(review.missing)}" if review.missing else ""
        said = f"judged again as {review.rejudging} and found short of evidence{missing}"

    return f"{said}; {rested}" if rested else said


def _reviewed(
    claim_id: UUID,
    reviews: tuple[UnderReview, ...],
) -> list[str]:
    """Return the line flagging a claim under review, or none."""

    return [f"  Under review: {_why(review)}" for review in reviews if claim_id in review.claims]


def _veracity(
    veracity: Veracity,
) -> str:
    """Return how far a claim may be trusted, in one line."""

    standing = veracity.standing.value.replace("_", " ")
    weight = (
        "not weighed"
        if veracity.weighed_by is None
        else f"weight {_value(veracity.confidence)} ({_judge(veracity.weighed_by)})"
    )
    evidence = "; ".join(
        f"{seen.items} {seen.kind}{' attested' if seen.attested else ''}, "
        f"seen {seen.times_seen} time{'' if seen.times_seen == 1 else 's'}"
        for seen in veracity.evidence
    )
    said = [standing, weight, f"evidence {evidence or 'none the reader may see'}"]

    if veracity.last_seen is not None:
        said.append(f"last seen {veracity.last_seen.isoformat()}")

    if veracity.lapsed:
        said.append("lifetime run out")

    return "; ".join(said)


def _trusted(
    claim_id: UUID,
    veracities: tuple[Veracity, ...],
) -> list[str]:
    """Return the line saying how far a claim may be trusted, or none."""

    return [
        f"  Veracity: {_veracity(veracity)}"
        for veracity in veracities
        if veracity.claim_id == claim_id
    ]


def render_page(
    page: api.WikiPage,
) -> str:
    """Return what stands for a subject, as `azathoth wiki show` prints it."""

    lines = [f"Subject: {page.subject.name}", f"ID: {page.subject.id}"]

    if page.subject.aliases:
        lines.append(f"Aliases: {', '.join(page.subject.aliases)}")

    lines.append(f"Scope: {page.scope or 'the whole subject'}")
    lines.append(f"At: {page.at.isoformat()}")

    standing = page.standing.claim

    if standing is None:
        lines.append("Stands: nothing")
    else:
        lines.append(f"Stands: {_value(standing.claim.value)}")
        covering = "" if standing.covers is None else f", in place of {standing.covers}"
        lines.append(f"  Claim {standing.id}: {_claim(standing, page)}{covering}")
        lines.extend(_reviewed(standing.id, page.under_review))
        lines.extend(_trusted(standing.id, page.veracity))

        base = page.standing.base

        if page.standing.overlay is not None and base is not None:
            lines.append(f"Underneath: {_value(base.claim.value)}")
            lines.append(f"  Claim {base.id}: {_claim(base, page)}")
            lines.extend(_reviewed(base.id, page.under_review))
            lines.extend(_trusted(base.id, page.veracity))

    lines.append(f"Submissions: {_states(page.receipts)}")

    if page.sensitivity is not None:
        lines.append(f"Sensitivity: {page.sensitivity.value}")

    return "\n".join(lines)


def _ended(
    entry: ClaimHistory,
) -> str:
    """Return how a claim ended, after its acceptance, or nothing while it has not."""

    end = entry.end

    if end is None:
        return ""

    said = f"; {end.kind.value} {end.ended_at.isoformat()}"

    if end.by is not None:
        said += f" by {end.by}"

    return f"{said}: {end.reason}" if end.reason else said


def render_history(
    page: api.WikiPage,
) -> str:
    """Return every claim accepted of a subject, as `azathoth wiki history` prints them."""

    if not page.history:
        return f"History of {page.subject.name}: none"

    lines = [f"History of {page.subject.name}:"]

    for entry in page.history:
        scope = f"[{entry.record.claim.scope}] " if entry.record.claim.scope else ""
        lines.append(f"  {entry.record.id} {scope}{_value(entry.record.claim.value)}")
        lines.append(f"    {_claim(entry.record, page)}{_ended(entry)}")

    return "\n".join(lines)


def _counted(
    count: int,
    one: str,
    many: str,
) -> str:
    return f"{count} {one if count == 1 else many}"


def render_submissions(
    page: api.WikiPage,
) -> str:
    """Return every submission naming a subject, as `azathoth wiki submissions` prints them."""

    if not page.submissions:
        return f"Submissions of {page.subject.name}: none"

    lines = [f"Submissions of {page.subject.name}:"]

    for record, receipt in zip(page.submissions, page.receipts, strict=True):
        line = (
            f"  {record.id}: {receipt.state.value}, submitted {record.submitted_at.isoformat()}, "
            f"{_counted(len(record.submission.claims), 'claim', 'claims')}, "
            f"{_counted(len(record.evidence), 'item of evidence', 'items of evidence')}"
        )

        if record.submission.kind is not None:
            line += f", as {record.submission.kind.value}"

        if record.times_submitted > 1:
            line += (
                f", made {record.times_submitted} times, "
                f"last {record.last_submitted_at.isoformat()}"
            )

        seen = max(item.seen.times for item in record.evidence)

        if seen > record.times_submitted:
            line += f", its evidence seen up to {seen} times"

        lines.append(line)

    return "\n".join(lines)


def render_receipt(
    shown: api.WikiReceipt,
) -> str:
    """Return where a submission stands, as `azathoth wiki receipt` prints it."""

    receipt = shown.receipt
    lines = [
        f"Submission: {receipt.submission_id}",
        f"State: {receipt.state.value}",
        f"Submitted: {receipt.submitted_at.isoformat()}",
    ]

    if shown.times_submitted > 1:
        lines.append(f"Made: {shown.times_submitted} times")

    verdict = receipt.verdict

    if receipt.withheld and receipt.decided_at is not None:
        lines.append(f"Decided: {receipt.decided_at.isoformat()}")
        lines.append("Verdict: withheld")

    if verdict is not None and receipt.decided_at is not None:
        lines.append(f"Decided: {receipt.decided_at.isoformat()}")
        lines.append(
            f"Judge: workflow {verdict.judge.workflow_id}, revision {verdict.judge.revision}"
        )

        if verdict.decision == VerdictDecision.ACCEPT and verdict.kind is not None:
            lines.append(f"Accepted As: {verdict.kind.value}")

        if verdict.reason:
            lines.append(f"Reason: {verdict.reason}")

        if verdict.missing:
            lines.append(f"Missing: {'; '.join(verdict.missing)}")

    if shown.attempts:
        lines.append("Attempts:")
        lines.extend(f"  {_attempt(attempt)}" for attempt in shown.attempts)

    if shown.rejudges is not None:
        lines.append(f"Judges Again: {shown.rejudges}")

    if shown.under_review is not None:
        lines.append(f"Under Review: {_why(shown.under_review)}")

    if shown.sensitivity is not None:
        lines.append(f"Sensitivity: {shown.sensitivity.value}")

    return "\n".join(lines)


def _judge(
    judge: WorkflowRevision,
) -> str:
    return f"workflow {judge.workflow_id}, revision {judge.revision}"


def _attempt(
    attempt: JudgingAttempt,
) -> str:
    """Return one judge run that came to no verdict, in one line, as a receipt lists it."""

    run = f", run {attempt.run_id}" if attempt.run_id is not None else ""

    return (
        f"{attempt.attempt} {attempt.outcome.value} {attempt.at.isoformat()}, "
        f"judge {_judge(attempt.judge)}{run}: {attempt.message}"
    )


def render_judging_pass(
    passed: api.WikiJudgingPass,
) -> str:
    """Return what a pass of the judge did, as `azathoth wiki judge run` prints it."""

    lines = [f"Judged: {len(passed.judged)}"]

    for judged in passed.judged:
        run = f", run {judged.run_id}" if judged.run_id is not None else ""
        lines.append(f"  {judged.submission_id}: {_VERDICTS[judged.decision]}{run}")

    if passed.failed:
        lines.append(f"No verdict: {len(passed.failed)}")

        for attempt in passed.failed:
            run = f", run {attempt.run_id}" if attempt.run_id is not None else ""
            lines.append(
                f"  {attempt.submission_id}: {attempt.outcome.value}, attempt "
                f"{attempt.attempt}{run}: {attempt.message}"
            )

    if passed.skipped:
        lines.append(
            f"Skipped: {len(passed.skipped)}, which this judge revision could not judge before; "
            "--retry tries them again"
        )
        lines.extend(f"  {skipped}" for skipped in passed.skipped)

    if passed.stopped is not None:
        lines.append(f"Stopped: {passed.stopped}")

    if passed.rejudging:
        lines.append(f"To judge again: {len(passed.rejudging)}")
        lines.extend(
            f"  {again.submission_id} judges {again.rejudges} again: claim "
            f"{again.broken_by.claim_id} {again.broken_by.kind.value}"
            for again in passed.rejudging
        )

    lines.append(f"Still waiting: {passed.waiting}")

    return "\n".join(lines)


def render_waiting(
    shown: api.WikiWaiting,
) -> str:
    """Return what a pass would run next, as `azathoth wiki judge waiting` prints it."""

    noun = shown.role.value.capitalize()
    workflow = (
        f"{noun}: {_judge(shown.workflow)} in production"
        if shown.workflow is not None
        else f"{noun}: none in production"
    )
    waits = "Waiting" if shown.role == WikiRole.JUDGE else "Due"
    lines = [workflow, f"{waits}: {shown.waiting}", f"Next: {len(shown.next)}"]
    lines.extend(f"  {waiting_id}" for waiting_id in shown.next)

    if shown.skipped:
        does = "judge" if shown.role == WikiRole.JUDGE else "weigh"
        lines.append(
            f"Skipped: {len(shown.skipped)}, which this {shown.role.value} revision could not "
            f"{does} before; --retry tries them again"
        )
        lines.extend(f"  {skipped}" for skipped in shown.skipped)

    if shown.sensitivity is not None:
        lines.append(f"Sensitivity: {shown.sensitivity.value}")

    return "\n".join(lines)


def _sensitive(
    lines: list[str],
    sensitivity: Sensitivity | None,
) -> str:
    if sensitivity is not None:
        lines.append(f"Sensitivity: {sensitivity.value}")

    return "\n".join(lines)


def render_subject_page(
    shown: api.WikiSubjectPage,
) -> str:
    """Return a subject's page, as `azathoth wiki page` prints it: its summary.

    How far each claim shown may be trusted follows it, then the claims
    under review, each with why.
    """

    lines = [shown.summary]

    if shown.veracity:
        lines.append("Veracity:")
        lines.extend(f"  {veracity.claim_id}: {_veracity(veracity)}" for veracity in shown.veracity)

    if shown.under_review:
        lines.append("Under review:")
        lines.extend(
            f"  {', '.join(str(claim_id) for claim_id in review.claims) or review.submission_id}: "
            f"{_why(review)}"
            for review in shown.under_review
        )

    return _sensitive(lines, shown.sensitivity)


def _reached(
    title: str,
    reached: tuple[ReachedSubject, ...],
) -> list[str]:
    if not reached:
        return [f"{title}: none"]

    return [
        f"{title}:",
        *(
            f"  {each.depth} {each.subject.name if each.subject else each.subject_id}"
            for each in reached
        ),
    ]


def render_topic(
    shown: api.WikiTopic,
) -> str:
    """Return a topic, as `azathoth wiki topic` prints it: its topics, then its members."""

    named = shown.subject.name if shown.subject is not None else str(shown.subject_id)
    lines = [
        f"Topic: {named}",
        *_reached("Topics it is in", shown.topics),
        *_reached("Members", shown.members),
    ]

    return _sensitive(lines, shown.sensitivity)


def render_workflow_role(
    shown: api.WikiWorkflowRole,
) -> str:
    """Return what the wiki names to a role, as `azathoth wiki judge show` prints it."""

    setting = shown.setting

    if setting is None or setting.workflow_id is None:
        return f"The wiki names no {shown.role.value}."

    revision = shown.production_revision
    production = (
        f"revision {revision} in production" if revision is not None else "not in production"
    )
    named = f"by {setting.set_by} at" if setting.set_by is not None else "at"

    return "\n".join(
        [
            f"{shown.role.value.capitalize()}: workflow {setting.workflow_id}, {production}",
            f"Judge models: {', '.join(setting.judge_models)}",
            f"Decision models: {', '.join(setting.decision_models)}",
            f"Named {named} {setting.set_at.isoformat()}",
        ]
    )


def render_grants(
    grants: tuple[CompartmentGrant, ...],
) -> str:
    """Return compartments granted, as `azathoth wiki grants` prints them."""

    if not grants:
        return "Grants: none"

    return "\n".join(
        [
            "Grants:",
            *(
                f"  {grant.principal}: {grant.compartment}, by {grant.granted_by or 'unknown'}, "
                f"{grant.granted_at.isoformat()}"
                for grant in grants
            ),
        ]
    )


_RECALLED_BY: Final = {
    RecallMethod.NAME: "name or alias",
    RecallMethod.TEXT: "shared words",
    RecallMethod.EMBEDDINGS: "embeddings",
}
"""How `azathoth wiki recall` says a recall searched."""


def _match(
    position: int,
    match: RecallMatch,
) -> list[str]:
    """Return one subject a recall found: how, its summary, and how far each claim is trusted."""

    how = match.matched.value

    if match.matched == Matched.DESCRIPTION and match.score is not None:
        how = f"{how}, score {match.score:.2f}"

    lines = [f"  {position}. {how}"]
    lines.extend(f"     {line}" for line in render_summary(match.page).splitlines())

    if match.veracity:
        lines.append("     Veracity:")
        lines.extend(
            f"       {veracity.claim_id}: {_veracity(veracity)}" for veracity in match.veracity
        )

    return lines


def render_recall(
    shown: api.WikiRecall,
) -> str:
    """Return what a recall found, as `azathoth wiki recall` prints it.

    It says what was asked, how and what was searched, and the revision read,
    then each match in order, best first.
    """

    answer = shown.answer
    found = str(len(answer.matches)) if answer.matches else "none"
    lines = [
        f"Recall: {json.dumps(answer.asked)}, by {_RECALLED_BY[answer.method]}",
        f"Searched: {', '.join(answer.searched)}",
        f"Revision {answer.revision} at {answer.at.isoformat()}",
        f"Matches: {found}{'' if answer.complete else ', cut at the limit'}",
    ]

    for position, match in enumerate(answer.matches, start=1):
        lines.extend(_match(position, match))

    return _sensitive(lines, shown.sensitivity)


def _naming(
    setting: WikiEmbeddingSetting,
) -> str:
    """Return one naming or clearing of the embedding model, in one line."""

    named = setting.model if setting.model is not None else "cleared"
    by = f" by {setting.set_by}" if setting.set_by is not None else ""

    return f"{setting.set_at.isoformat()} {named}{by}"


def render_embedding(
    shown: api.WikiEmbeddingModel,
) -> str:
    """Return the wiki's embedding model, as `azathoth wiki embedding show` prints it."""

    setting = shown.setting

    if setting is None or setting.model is None:
        lines = ["The wiki names no embedding model; it recalls descriptions by shared words."]
    else:
        by = f"by {setting.set_by} at" if setting.set_by is not None else "at"
        lines = [f"Embedding model: {setting.model}, named {by} {setting.set_at.isoformat()}"]

    if shown.history:
        lines.append("History:")
        lines.extend(f"  {_naming(each)}" for each in shown.history)

    return "\n".join(lines)


def _json(
    value: object,
) -> str:
    """Return a value of the service API, or a list of them, as indented JSON."""

    if isinstance(value, tuple):
        return json.dumps([item.model_dump(mode="json") for item in value], indent=2)

    assert isinstance(value, api.ApiModel)

    return value.model_dump_json(indent=2)


def wiki_subjects(
    output: str,
) -> int:
    """Print every subject the wiki keeps, by name."""

    subjects = _asked(lambda wiki: wiki.subjects())

    if subjects is None:
        return 1

    if output == "json":
        print(_json(subjects))
    elif not subjects:
        print("Subjects: none")
    else:
        print("\n".join(["Subjects:", *(f"  {each.id}  {each.name}" for each in subjects)]))

    return 0


def _page(
    subject_id: UUID,
    scope: str = "",
    at: datetime | None = None,
) -> api.WikiPage | None:
    return _asked(lambda wiki: wiki.read(subject_id, scope=scope, at=at))


def wiki_show(
    subject_id: UUID,
    scope: str,
    at: datetime | None,
    output: str,
) -> int:
    """Print what stands for a subject and scope."""

    page = _page(subject_id, scope, at)

    if page is None:
        return 1

    print(_json(page) if output == "json" else render_page(page))

    return 0


def wiki_page(
    subject_id: UUID,
    at: datetime | None,
    output: str,
) -> int:
    """Print a subject's page."""

    shown = _asked(lambda wiki: wiki.page(subject_id, at=at))

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_subject_page(shown))

    return 0


def wiki_recall(
    asked: str,
    limit: int,
    at: datetime | None,
    output: str,
) -> int:
    """Print the subjects named or described as asked, best first."""

    shown = _asked(lambda wiki: wiki.recall(asked, limit=limit, at=at))

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_recall(shown))

    return 0


def _embedding_printed(
    shown: api.WikiEmbeddingModel | None,
    output: str,
) -> int:
    """Print the wiki's embedding model, or return 1 when it was refused."""

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_embedding(shown))

    return 0


def wiki_embedding(
    output: str,
) -> int:
    """Print the embedding model the wiki recalls descriptions with, and every naming."""

    return _embedding_printed(_asked(lambda wiki: wiki.embedding()), output)


def wiki_set_embedding(
    model: str,
    output: str,
) -> int:
    """Name the embedding model the wiki recalls descriptions with, and print it."""

    return _embedding_printed(_asked(lambda wiki: wiki.set_embedding(model)), output)


def wiki_clear_embedding(
    output: str,
) -> int:
    """Name no embedding model, and print what is named."""

    return _embedding_printed(_asked(lambda wiki: wiki.clear_embedding()), output)


def wiki_topic(
    topic_id: UUID,
    depth: int,
    at: datetime | None,
    output: str,
) -> int:
    """Print the topics a subject is in and the subjects in it."""

    shown = _asked(lambda wiki: wiki.topic(topic_id, depth=depth, at=at))

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_topic(shown))

    return 0


def wiki_history(
    subject_id: UUID,
) -> int:
    """Print every claim accepted of a subject, and its end."""

    page = _page(subject_id)

    if page is None:
        return 1

    print(render_history(page))

    return 0


def wiki_submissions(
    subject_id: UUID,
) -> int:
    """Print every submission naming a subject, and its state."""

    page = _page(subject_id)

    if page is None:
        return 1

    print(render_submissions(page))

    return 0


def wiki_receipt(
    submission_id: UUID,
    reasons: bool,
    output: str,
) -> int:
    """Print where a submission stands, its verdict withheld unless `reasons`."""

    shown = _asked(lambda wiki: wiki.receipt(submission_id, reasons=reasons))

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_receipt(shown))

    return 0


def wiki_submit(
    path: Path,
    sensitivity: Sensitivity | None,
) -> int:
    """Submit the submission a file holds, outside any run, and say it waits for the judge."""

    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"Unable to read {path}: {exc}", file=sys.stderr)

        return 1

    shown = _asked(lambda wiki: wiki.submit(text, sensitivity=sensitivity))

    if shown is None:
        return 1

    print(render_submitted(shown))

    return 0


_DECIDED: Final = {
    ReceiptState.ACCEPTED: "was accepted",
    ReceiptState.REJECTED: "was rejected",
    ReceiptState.INSUFFICIENT: "was found insufficient",
}
"""How a submission made again says what its judge already decided."""


def render_submitted(
    shown: api.WikiReceipt,
) -> str:
    """Return what `azathoth wiki submit` says it did."""

    receipt = shown.receipt

    if shown.times_submitted == 1:
        return f"Submitted {receipt.submission_id}; it waits for the instance's judge."

    then = _DECIDED.get(receipt.state, "waits for the instance's judge")

    return (
        f"Submitted {receipt.submission_id} again; it has been made "
        f"{shown.times_submitted} times, and {then}."
    )


def wiki_grants(
    principal: str | None,
    output: str,
) -> int:
    """Print the compartments granted one principal, or every principal."""

    grants = _asked(lambda wiki: wiki.grants(principal))

    if grants is None:
        return 1

    print(_json(grants) if output == "json" else render_grants(grants))

    return 0


def wiki_grant(
    principal: str,
    compartment: str,
) -> int:
    """Grant a principal a compartment, and print what they hold."""

    grants = _asked(lambda wiki: wiki.grant(principal, compartment))

    if grants is None:
        return 1

    print(f"Granted {principal} the compartment {compartment}.")
    print(render_grants(grants))

    return 0


def _role_printed(
    shown: api.WikiWorkflowRole | None,
    output: str,
) -> int:
    """Print what the wiki names to a role, or return 1 when it was refused."""

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_workflow_role(shown))

    return 0


def wiki_workflow(
    role: WikiRole,
    output: str,
) -> int:
    """Print the workflow named to judge or weigh the wiki, and its models."""

    return _role_printed(_asked(lambda wiki: wiki.workflow(role)), output)


def wiki_set_workflow(
    role: WikiRole,
    workflow_id: UUID,
    judge_models: tuple[str, ...],
    decision_models: tuple[str, ...],
    output: str,
) -> int:
    """Name the workflow that judges or weighs the wiki, and print what is named."""

    return _role_printed(
        _asked(
            lambda wiki: wiki.set_workflow(
                role, workflow_id, judge_models=judge_models, decision_models=decision_models
            )
        ),
        output,
    )


def wiki_clear_workflow(
    role: WikiRole,
    output: str,
) -> int:
    """Name no workflow to judge or weigh the wiki, and print what is named."""

    return _role_printed(_asked(lambda wiki: wiki.clear_workflow(role)), output)


def wiki_judge(
    limit: int | None,
    retry: bool,
    output: str,
) -> int:
    """Run the judge the wiki names on what waits, and print what it did."""

    passed = _asked(lambda wiki: wiki.judge(limit=limit, retry=retry))

    if passed is None:
        return 1

    print(_json(passed) if output == "json" else render_judging_pass(passed))

    return 0


def render_weighing_pass(
    passed: api.WikiWeighingPass,
) -> str:
    """Return what a pass of the weigher did, as `azathoth wiki weigher run` prints it."""

    lines = [f"Weighed: {len(passed.weighed)}"]

    for weighed in passed.weighed:
        run = f", run {weighed.run_id}" if weighed.run_id is not None else ""
        lines.append(f"  {weighed.claim_id}{run}")

    if passed.failed:
        lines.append(f"No weight: {len(passed.failed)}")
        lines.extend(f"  {_weighing(attempt)}" for attempt in passed.failed)

    if passed.skipped:
        lines.append(
            f"Skipped: {len(passed.skipped)}, which this weigher revision could not weigh "
            "before; --retry tries them again"
        )
        lines.extend(f"  {skipped}" for skipped in passed.skipped)

    if passed.stopped is not None:
        lines.append(f"Stopped: {passed.stopped}")

    lines.append(f"Still due: {passed.due}")

    return "\n".join(lines)


def _weighing(
    attempt: WeighingAttempt,
) -> str:
    """Return one weigher run that came to no weight, in one line."""

    run = f", run {attempt.run_id}" if attempt.run_id is not None else ""

    return (
        f"{attempt.claim_id}: {attempt.outcome.value}, attempt {attempt.attempt}{run}: "
        f"{attempt.message}"
    )


def wiki_weigh(
    limit: int | None,
    retry: bool,
    output: str,
) -> int:
    """Run the weigher the wiki names on the claims due a weight, and print what it did."""

    passed = _asked(lambda wiki: wiki.weigh(limit=limit, retry=retry))

    if passed is None:
        return 1

    print(_json(passed) if output == "json" else render_weighing_pass(passed))

    return 0


def wiki_waiting(
    role: WikiRole,
    limit: int | None,
    retry: bool,
    output: str,
) -> int:
    """Print what a pass of the judge or weigher would run next, running nothing."""

    shown = _asked(lambda wiki: wiki.waiting(role=role, limit=limit, retry=retry))

    if shown is None:
        return 1

    print(_json(shown) if output == "json" else render_waiting(shown))

    return 0


def wiki_revoke(
    principal: str,
    compartment: str,
) -> int:
    """Revoke a compartment granted a principal, and print what they still hold."""

    grants = _asked(lambda wiki: wiki.revoke(principal, compartment))

    if grants is None:
        return 1

    print(f"Revoked the compartment {compartment} from {principal}.")
    print(render_grants(grants))

    return 0


WIKI_HANDLERS = WikiHandlers(
    subjects=wiki_subjects,
    show=wiki_show,
    history=wiki_history,
    submissions=wiki_submissions,
    receipt=wiki_receipt,
    submit=wiki_submit,
    grants=wiki_grants,
    grant=wiki_grant,
    revoke=wiki_revoke,
    page=wiki_page,
    topic=wiki_topic,
    workflow=wiki_workflow,
    set_workflow=wiki_set_workflow,
    clear_workflow=wiki_clear_workflow,
    judge=wiki_judge,
    weigh=wiki_weigh,
    waiting=wiki_waiting,
    recall=wiki_recall,
    embedding=wiki_embedding,
    set_embedding=wiki_set_embedding,
    clear_embedding=wiki_clear_embedding,
)
"""What each `azathoth wiki` command runs."""


__all__ = [
    "WIKI_HANDLERS",
    "render_embedding",
    "render_grants",
    "render_history",
    "render_judging_pass",
    "render_page",
    "render_recall",
    "render_receipt",
    "render_submissions",
    "render_subject_page",
    "render_submitted",
    "render_topic",
    "render_waiting",
    "render_weighing_pass",
    "render_workflow_role",
    "wiki_grant",
    "wiki_grants",
    "wiki_history",
    "wiki_judge",
    "wiki_clear_embedding",
    "wiki_clear_workflow",
    "wiki_embedding",
    "wiki_page",
    "wiki_recall",
    "wiki_receipt",
    "wiki_revoke",
    "wiki_show",
    "wiki_subjects",
    "wiki_submissions",
    "wiki_submit",
    "wiki_set_embedding",
    "wiki_set_workflow",
    "wiki_topic",
    "wiki_waiting",
    "wiki_weigh",
    "wiki_workflow",
]
