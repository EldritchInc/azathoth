"""The attempts of the wiki's judge and weigher that came to nothing (ADR 0169).

A judge run that failed, answered with something that is no verdict, or
was refused by a budget is kept as an attempt of that submission by that
judge revision, in the order they were made; a weigher run that came to
no weight, as an attempt of that claim by that weigher revision. A failed
or unfit attempt keeps that revision from trying again unless asked to
retry; a refused one does not, since the workflow was never asked.
"""

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Protocol
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator

from azathoth.persistence import Database, IntegrityError, SQLiteDatabase, require_text
from azathoth.wiki.shapes import JudgeRevision, WorkflowRevision
from azathoth.wiki.storage import WIKI_TABLES, WikiConflictError


class JudgingAttemptOutcome(StrEnum):
    """How a judge run came to no verdict, or a weigher run to no weight."""

    FAILED = "failed"
    """The run failed, or its answer broke its workflow's output schema."""

    UNFIT = "unfit"
    """The run answered, but its answer is nothing the wiki can keep."""

    REFUSED = "refused"
    """A budget refused the run before its judge could answer."""


class JudgingAttempt(BaseModel):
    """One judge run on a submission that came to no verdict."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    submission_id: UUID
    judge: JudgeRevision
    attempt: int = Field(ge=1, description="Which attempt of this judge revision it was.")
    outcome: JudgingAttemptOutcome
    message: str = Field(min_length=1)
    invocation_id: UUID | None = None
    run_id: UUID | None = None
    at: AwareDatetime

    @field_validator("at")
    @classmethod
    def in_utc(
        cls,
        at: datetime,
    ) -> datetime:
        """Keep when it was made as the same moment in UTC."""

        return at.astimezone(UTC)

    def blocks(
        self,
        judge: JudgeRevision,
    ) -> bool:
        """Return whether it keeps a judge revision from trying its submission again."""

        return self.judge == judge and self.outcome != JudgingAttemptOutcome.REFUSED


class WikiJudgingAttempts(Protocol):
    """Keep the judge's attempts that came to no verdict."""

    def record(
        self,
        attempt: JudgingAttempt,
    ) -> JudgingAttempt:
        """Keep an attempt, after every one kept of its submission before it."""

        ...

    def attempts(
        self,
        submission_id: UUID,
    ) -> tuple[JudgingAttempt, ...]:
        """Return a submission's attempts, in the order they were made."""

        ...


class InMemoryWikiJudgingAttempts:
    """Keep the judge's attempts in memory, for one process."""

    def __init__(self) -> None:
        self._attempts: dict[UUID, list[JudgingAttempt]] = {}

    def record(
        self,
        attempt: JudgingAttempt,
    ) -> JudgingAttempt:
        """Keep an attempt."""

        self._attempts.setdefault(attempt.submission_id, []).append(attempt)

        return attempt

    def attempts(
        self,
        submission_id: UUID,
    ) -> tuple[JudgingAttempt, ...]:
        """Return a submission's attempts, in the order they were made."""

        return tuple(self._attempts.get(submission_id, ()))


class SqlWikiJudgingAttempts:
    """Keep the judge's attempts in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def record(
        self,
        attempt: JudgingAttempt,
    ) -> JudgingAttempt:
        """Keep an attempt, after every one kept of its submission before it."""

        with self._database.transaction(lock="wiki_judging_attempts") as session:
            last = session.fetchone(
                "SELECT MAX(position) FROM wiki_judging_attempts WHERE submission_id = ?",
                (str(attempt.submission_id),),
            )
            position = 1 if last is None or last[0] is None else int(str(last[0])) + 1

            try:
                session.execute(
                    """
                    INSERT INTO wiki_judging_attempts (submission_id, position, at, document)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        str(attempt.submission_id),
                        position,
                        attempt.at.isoformat(),
                        attempt.model_dump_json(),
                    ),
                )
            except IntegrityError as exc:
                raise WikiConflictError(
                    f"Submission {attempt.submission_id} was attempted while it was being judged."
                ) from exc

        return attempt

    def attempts(
        self,
        submission_id: UUID,
    ) -> tuple[JudgingAttempt, ...]:
        """Return a submission's attempts, in the order they were made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT document FROM wiki_judging_attempts
                WHERE submission_id = ?
                ORDER BY position
                """,
                (str(submission_id),),
            )

        return tuple(
            JudgingAttempt.model_validate_json(require_text(row[0], "An attempt.")) for row in rows
        )


class SQLiteWikiJudgingAttempts(SqlWikiJudgingAttempts):
    """Keep the judge's attempts in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


class WeighingAttempt(BaseModel):
    """One weigher run on a claim that came to no weight."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    claim_id: UUID
    weigher: WorkflowRevision
    attempt: int = Field(ge=1, description="Which attempt of this weigher revision it was.")
    outcome: JudgingAttemptOutcome
    message: str = Field(min_length=1)
    invocation_id: UUID | None = None
    run_id: UUID | None = None
    at: AwareDatetime

    @field_validator("at")
    @classmethod
    def in_utc(
        cls,
        at: datetime,
    ) -> datetime:
        """Keep when it was made as the same moment in UTC."""

        return at.astimezone(UTC)

    def blocks(
        self,
        weigher: WorkflowRevision,
    ) -> bool:
        """Return whether it keeps a weigher revision from trying its claim again."""

        return self.weigher == weigher and self.outcome != JudgingAttemptOutcome.REFUSED


class WikiWeighingAttempts(Protocol):
    """Keep the weigher's attempts that came to no weight."""

    def record(
        self,
        attempt: WeighingAttempt,
    ) -> WeighingAttempt:
        """Keep an attempt, after every one kept of its claim before it."""

        ...

    def attempts(
        self,
        claim_id: UUID,
    ) -> tuple[WeighingAttempt, ...]:
        """Return a claim's attempts, in the order they were made."""

        ...


class InMemoryWikiWeighingAttempts:
    """Keep the weigher's attempts in memory, for one process."""

    def __init__(self) -> None:
        self._attempts: dict[UUID, list[WeighingAttempt]] = {}

    def record(
        self,
        attempt: WeighingAttempt,
    ) -> WeighingAttempt:
        """Keep an attempt."""

        self._attempts.setdefault(attempt.claim_id, []).append(attempt)

        return attempt

    def attempts(
        self,
        claim_id: UUID,
    ) -> tuple[WeighingAttempt, ...]:
        """Return a claim's attempts, in the order they were made."""

        return tuple(self._attempts.get(claim_id, ()))


class SqlWikiWeighingAttempts:
    """Keep the weigher's attempts in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def record(
        self,
        attempt: WeighingAttempt,
    ) -> WeighingAttempt:
        """Keep an attempt, after every one kept of its claim before it."""

        with self._database.transaction(lock="wiki_weighing_attempts") as session:
            last = session.fetchone(
                "SELECT MAX(position) FROM wiki_weighing_attempts WHERE claim_id = ?",
                (str(attempt.claim_id),),
            )
            position = 1 if last is None or last[0] is None else int(str(last[0])) + 1

            try:
                session.execute(
                    """
                    INSERT INTO wiki_weighing_attempts (claim_id, position, at, document)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        str(attempt.claim_id),
                        position,
                        attempt.at.isoformat(),
                        attempt.model_dump_json(),
                    ),
                )
            except IntegrityError as exc:
                raise WikiConflictError(
                    f"Claim {attempt.claim_id} was attempted while it was being weighed."
                ) from exc

        return attempt

    def attempts(
        self,
        claim_id: UUID,
    ) -> tuple[WeighingAttempt, ...]:
        """Return a claim's attempts, in the order they were made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT document FROM wiki_weighing_attempts
                WHERE claim_id = ?
                ORDER BY position
                """,
                (str(claim_id),),
            )

        return tuple(
            WeighingAttempt.model_validate_json(require_text(row[0], "An attempt.")) for row in rows
        )


class SQLiteWikiWeighingAttempts(SqlWikiWeighingAttempts):
    """Keep the weigher's attempts in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "InMemoryWikiJudgingAttempts",
    "InMemoryWikiWeighingAttempts",
    "JudgingAttempt",
    "JudgingAttemptOutcome",
    "SQLiteWikiJudgingAttempts",
    "SQLiteWikiWeighingAttempts",
    "SqlWikiJudgingAttempts",
    "SqlWikiWeighingAttempts",
    "WeighingAttempt",
    "WikiJudgingAttempts",
    "WikiWeighingAttempts",
]
