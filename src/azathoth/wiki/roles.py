"""The workflows the instance names to judge and weigh its wiki, and their models (ADR 0168).

A role names a workflow and the models its runs may use: at least one
judge model, a language model, and at least one decision model, each named
`<provider>/<model>`. Clearing a role names nothing. Every naming and
clearing is kept, with who made it and when, in the order they were made;
what a role names now is the latest. Whether a workflow or a model exists,
is served or is authorized is the service API's to check, not the store's.
"""

from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Final, Protocol, Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, field_validator, model_validator

from azathoth.persistence import Database, IntegrityError, SQLiteDatabase, require_text
from azathoth.wiki.storage import WIKI_TABLES, WikiConflictError

MAX_ROLE_MODELS: Final = 10
"""The most models of each kind a role may name."""


class WikiRole(StrEnum):
    """What a named workflow does for the wiki."""

    JUDGE = "judge"
    WEIGHER = "weigher"


def _models(
    models: tuple[str, ...],
    kind: str,
) -> tuple[str, ...]:
    """Require each model to be named once, by provider, and at most `MAX_ROLE_MODELS` of them."""

    if len(models) > MAX_ROLE_MODELS:
        raise ValueError(f"A role names at most {MAX_ROLE_MODELS} {kind} models.")

    for model in models:
        provider, _, name = model.partition("/")

        if not provider.strip() or not name.strip() or model != model.strip():
            raise ValueError(f"A {kind} model is named provider/model, not {model!r}.")

    if len(set(models)) != len(models):
        raise ValueError(f"A role names each {kind} model once, but one is named more than once.")

    return models


class WikiWorkflowSetting(BaseModel):
    """One naming of a role: the workflow and the models its runs may use, by whom and when.

    A clearing names no workflow, and no models.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    role: WikiRole
    workflow_id: UUID | None
    judge_models: tuple[str, ...] = ()
    decision_models: tuple[str, ...] = ()
    set_by: str | None = None
    set_at: AwareDatetime

    @field_validator("judge_models")
    @classmethod
    def check_judge_models(
        cls,
        models: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each judge model to be named once, by provider."""

        return _models(models, "judge")

    @field_validator("decision_models")
    @classmethod
    def check_decision_models(
        cls,
        models: tuple[str, ...],
    ) -> tuple[str, ...]:
        """Require each decision model to be named once, by provider."""

        return _models(models, "decision")

    @field_validator("set_at")
    @classmethod
    def in_utc(
        cls,
        set_at: datetime,
    ) -> datetime:
        """Keep when it was set as the same moment in UTC."""

        return set_at.astimezone(UTC)

    @model_validator(mode="after")
    def check_models(
        self,
    ) -> Self:
        """Require a naming to name both kinds of model, and a clearing to name none."""

        if self.workflow_id is None:
            if self.judge_models or self.decision_models:
                raise ValueError("A cleared role names no models.")

            return self

        if not self.judge_models:
            raise ValueError("A role names at least one judge model, a language model.")

        if not self.decision_models:
            raise ValueError("A role names at least one decision model.")

        return self


class WikiWorkflows(Protocol):
    """Keep every naming of the wiki's judge and weigher."""

    def record(
        self,
        setting: WikiWorkflowSetting,
    ) -> WikiWorkflowSetting:
        """Keep a naming or clearing of a role, after every one kept before it."""

        ...

    def current(
        self,
        role: WikiRole,
    ) -> WikiWorkflowSetting | None:
        """Return what a role names now, or None when it was never named or was cleared."""

        ...

    def history(
        self,
        role: WikiRole | None = None,
    ) -> tuple[WikiWorkflowSetting, ...]:
        """Return every naming and clearing of one role, or of each, in the order they were made."""

        ...


def _current(
    history: tuple[WikiWorkflowSetting, ...],
) -> WikiWorkflowSetting | None:
    """Return the latest naming, or None when there is none or it was a clearing."""

    if not history or history[-1].workflow_id is None:
        return None

    return history[-1]


class InMemoryWikiWorkflows:
    """Keep the wiki's workflows in memory, for one process."""

    def __init__(self) -> None:
        self._settings: dict[WikiRole, list[WikiWorkflowSetting]] = {role: [] for role in WikiRole}

    def record(
        self,
        setting: WikiWorkflowSetting,
    ) -> WikiWorkflowSetting:
        """Keep a naming or clearing of a role."""

        self._settings[setting.role].append(setting)

        return setting

    def current(
        self,
        role: WikiRole,
    ) -> WikiWorkflowSetting | None:
        """Return what a role names now."""

        return _current(self.history(role))

    def history(
        self,
        role: WikiRole | None = None,
    ) -> tuple[WikiWorkflowSetting, ...]:
        """Return every naming and clearing, by role, in the order they were made."""

        roles = (role,) if role is not None else tuple(WikiRole)

        return tuple(setting for each in roles for setting in self._settings[each])


class SqlWikiWorkflows:
    """Keep the wiki's workflows in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def record(
        self,
        setting: WikiWorkflowSetting,
    ) -> WikiWorkflowSetting:
        """Keep a naming or clearing of a role, after every one kept before it."""

        with self._database.transaction(lock="wiki_workflows") as session:
            last = session.fetchone(
                "SELECT MAX(position) FROM wiki_workflows WHERE role = ?",
                (setting.role.value,),
            )
            position = 1 if last is None or last[0] is None else int(str(last[0])) + 1

            try:
                session.execute(
                    """
                    INSERT INTO wiki_workflows (role, position, set_at, document)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        setting.role.value,
                        position,
                        setting.set_at.isoformat(),
                        setting.model_dump_json(),
                    ),
                )
            except IntegrityError as exc:
                raise WikiConflictError(
                    f"The wiki's {setting.role.value} was named while it was being named."
                ) from exc

        return setting

    def current(
        self,
        role: WikiRole,
    ) -> WikiWorkflowSetting | None:
        """Return what a role names now."""

        return _current(self.history(role))

    def history(
        self,
        role: WikiRole | None = None,
    ) -> tuple[WikiWorkflowSetting, ...]:
        """Return every naming and clearing, by role, in the order they were made."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall("SELECT role, position, document FROM wiki_workflows")

        order = {each.value: index for index, each in enumerate(WikiRole)}
        kept = sorted(
            (order[require_text(row[0], "A role.")], int(str(row[1])), row[2]) for row in rows
        )

        return tuple(
            setting
            for setting in (
                WikiWorkflowSetting.model_validate_json(require_text(document, "A naming."))
                for _, _, document in kept
            )
            if role is None or setting.role == role
        )


class SQLiteWikiWorkflows(SqlWikiWorkflows):
    """Keep the wiki's workflows in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "MAX_ROLE_MODELS",
    "InMemoryWikiWorkflows",
    "SQLiteWikiWorkflows",
    "SqlWikiWorkflows",
    "WikiRole",
    "WikiWorkflowSetting",
    "WikiWorkflows",
]
