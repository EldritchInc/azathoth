"""In-memory persistence for the answers models gave, by replay key (ADR 0153)."""

from collections.abc import Sequence
from uuid import UUID

from azathoth.sensitivity import Sensitivity
from azathoth.workflows.replay_answer_repository import ReplayAnswerRepository
from azathoth.workflows.replay_answers import RecordedAnswer, ReplaySource


class InMemoryReplayAnswerRepository:
    """Keep recorded answers in the order they were recorded."""

    def __init__(self) -> None:
        self._answers: dict[tuple[UUID, UUID], RecordedAnswer] = {}
        self._evicted: set[UUID] = set()

    def record(
        self,
        answers: Sequence[RecordedAnswer],
    ) -> int:
        """Keep answers not already kept, by their run and step; return how many were new."""

        new = 0

        for answer in answers:
            place = (answer.run_id, answer.step_id)

            if place not in self._answers:
                self._answers[place] = answer
                new += 1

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

        found = [
            answer
            for answer in reversed(self._answers.values())
            if answer.key == key
            and answer.source in sources
            and answer.sensitivity.rank <= sensitivity.rank
            and answer.run_id not in self._evicted
            and (step_digest is None or answer.step_digest == step_digest)
        ]

        return tuple(found[: max(most, 0)])

    def evict_run(
        self,
        run_id: UUID,
    ) -> int:
        """Never replay a run's answers, kept or to come; return how many were kept."""

        if run_id in self._evicted:
            return 0

        self._evicted.add(run_id)

        return sum(1 for answer in self._answers.values() if answer.run_id == run_id)


def require_replay_answer_repository(
    repository: ReplayAnswerRepository,
) -> ReplayAnswerRepository:
    """Return a repository after static protocol validation."""

    return repository
