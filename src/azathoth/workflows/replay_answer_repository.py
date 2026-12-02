"""Persistence contract for the answers models gave, by replay key (ADR 0153)."""

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID

from azathoth.sensitivity import Sensitivity
from azathoth.workflows.replay_answers import RecordedAnswer, ReplaySource


class ReplayAnswerRepository(Protocol):
    """Keep where each answer a model gave is, and find the latest by key."""

    def record(
        self,
        answers: Sequence[RecordedAnswer],
    ) -> int:
        """Keep answers not already kept, by their run and step; return how many were new."""

        ...

    def answers(
        self,
        key: str,
        *,
        sources: frozenset[ReplaySource],
        sensitivity: Sensitivity,
        most: int,
        step_digest: str | None = None,
    ) -> tuple[RecordedAnswer, ...]:
        """Return at most `most` answers kept under a key, the latest first.

        Only answers from `sources`, from runs no more sensitive than
        `sensitivity`, and not evicted are returned; with `step_digest`, only
        those its step's definition recorded.
        """

        ...

    def evict_run(
        self,
        run_id: UUID,
    ) -> int:
        """Never replay a run's answers, kept or to come; return how many were kept."""

        ...
