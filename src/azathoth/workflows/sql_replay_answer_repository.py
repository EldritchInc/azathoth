"""The answers models gave, by replay key, in either database (ADR 0153)."""

from collections.abc import Sequence
from uuid import UUID

from azathoth.persistence import Database, Table
from azathoth.sensitivity import Sensitivity
from azathoth.workflows.replay_answers import RecordedAnswer, ReplaySource

REPLAY_ANSWER_TABLES = (
    Table(
        name="replay_answers",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS replay_answers (
                sequence {sequence},
                replay_key TEXT NOT NULL,
                step_digest TEXT NOT NULL,
                run_id TEXT NOT NULL,
                step_id TEXT NOT NULL,
                source TEXT NOT NULL,
                sensitivity_rank INTEGER NOT NULL,
                payload TEXT NOT NULL,
                UNIQUE (run_id, step_id)
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                replay_answers_key_sequence
            ON replay_answers (
                replay_key,
                sequence
            )
            """,
            """
            CREATE INDEX IF NOT EXISTS
                replay_answers_run_id
            ON replay_answers (
                run_id
            )
            """,
        ),
    ),
    Table(
        name="replay_evicted_runs",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS replay_evicted_runs (
                run_id TEXT PRIMARY KEY
            )
            """,
        ),
    ),
)
"""The tables recorded answers and evicted runs are kept in, indexed so a lookup stays cheap."""


class SqlReplayAnswerRepository:
    """Keep recorded answers in a database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(REPLAY_ANSWER_TABLES)

    def record(
        self,
        answers: Sequence[RecordedAnswer],
    ) -> int:
        """Keep answers not already kept, by their run and step; return how many were new."""

        new = 0

        with self._database.transaction() as session:
            for answer in answers:
                new += session.execute(
                    """
                    INSERT INTO replay_answers (
                        replay_key,
                        step_digest,
                        run_id,
                        step_id,
                        source,
                        sensitivity_rank,
                        payload
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (run_id, step_id) DO NOTHING
                    """,
                    (
                        answer.key,
                        answer.step_digest,
                        str(answer.run_id),
                        str(answer.step_id),
                        answer.source.value,
                        answer.sensitivity.rank,
                        answer.model_dump_json(),
                    ),
                )

        return new

    def answers(
        self,
        key: str,
        *,
        sources: frozenset[ReplaySource],
        sensitivity: Sensitivity,
        most: int,
        step_digest: str | None = None,
    ) -> tuple[RecordedAnswer, ...]:
        """Return at most `most` answers kept under a key, the latest first."""

        if most <= 0 or not sources:
            return ()

        chosen = sorted(source.value for source in sources)
        places = ", ".join("?" for _ in chosen)
        digest = "" if step_digest is None else "AND step_digest = ?"

        with self._database.transaction() as session:
            rows = session.fetchall(
                f"""
                SELECT payload
                FROM replay_answers
                WHERE replay_key = ?
                    AND source IN ({places})
                    AND sensitivity_rank <= ?
                    AND run_id NOT IN (
                        SELECT run_id FROM replay_evicted_runs
                    )
                    {digest}
                ORDER BY sequence DESC
                LIMIT ?
                """,
                (
                    key,
                    *chosen,
                    sensitivity.rank,
                    *(() if step_digest is None else (step_digest,)),
                    most,
                ),
            )

        return tuple(self._deserialize_payload(row[0]) for row in rows)

    def evict_run(
        self,
        run_id: UUID,
    ) -> int:
        """Never replay a run's answers, kept or to come; return how many were kept."""

        with self._database.transaction() as session:
            if not session.execute(
                """
                INSERT INTO replay_evicted_runs (run_id)
                VALUES (?)
                ON CONFLICT (run_id) DO NOTHING
                """,
                (str(run_id),),
            ):
                return 0

            row = session.fetchone(
                """
                SELECT COUNT(*)
                FROM replay_answers
                WHERE run_id = ?
                """,
                (str(run_id),),
            )

        return 0 if row is None else int(str(row[0]))

    @staticmethod
    def _deserialize_payload(
        payload: object,
    ) -> RecordedAnswer:
        """Reconstruct one recorded answer."""

        if not isinstance(payload, str):
            raise TypeError("A recorded answer's payload was not text.")

        return RecordedAnswer.model_validate_json(payload)


__all__ = [
    "REPLAY_ANSWER_TABLES",
    "SqlReplayAnswerRepository",
]
