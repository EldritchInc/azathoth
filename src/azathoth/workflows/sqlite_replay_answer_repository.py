"""SQLite persistence for the answers models gave, by replay key (ADR 0153)."""

from pathlib import Path

from azathoth.persistence import SQLiteDatabase
from azathoth.workflows.sql_replay_answer_repository import SqlReplayAnswerRepository


class SQLiteReplayAnswerRepository(SqlReplayAnswerRepository):
    """Keep recorded answers in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))
