"""What an operator declares of the tools of an instance (ADR 0163).

An implementation's author declares the labels of the data it may be given
in its document. The operator of an instance may declare otherwise: what
an implementation may be given here, whatever its document says. The
operator's word is kept beside the implementation, never in it, with who
declared it and when, so it is no part of the implementation's digest; and
it outranks the author's while it stands. Each declaration replaces the
last, and clearing one returns the implementation to its own.

The operator may also refuse what tools do: an instance that refuses a side
effect, such as `send` or `spend`, runs no tool that may do it, by its
declaration or, declaring nothing, because it may do anything. Who refused
each, and when, is kept with it.
"""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, field_validator

from azathoth.persistence import Database, Row, SQLiteDatabase, Table, require_text
from azathoth.revisions import Author
from azathoth.sensitivity import Sensitivity
from azathoth.tools.implementation import SIDE_EFFECTS, SideEffect, ToolImplementation

TOOL_POLICY_TABLES: Final = (
    Table(
        name="tool_data_label_policies",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                tool_data_label_policies (
                    implementation_id TEXT NOT NULL PRIMARY KEY,
                    data_labels TEXT NOT NULL,
                    author_name TEXT,
                    author_email TEXT,
                    declared_at TEXT NOT NULL
                )
            """,
        ),
    ),
    Table(
        name="tool_refused_side_effects",
        statements=(
            """
            CREATE TABLE IF NOT EXISTS
                tool_refused_side_effects (
                    side_effect TEXT NOT NULL PRIMARY KEY,
                    author_name TEXT,
                    author_email TEXT,
                    refused_at TEXT NOT NULL
                )
            """,
        ),
    ),
)
"""The tables of what an operator declares of tools: the data labels each implementation
may be given, and the side effects the instance refuses.

Both were first declared in this version, so there is nothing to backfill.
"""


class ToolDataLabelPolicy(BaseModel):
    """The labels an operator declares one implementation may be given, who did, and when."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    implementation_id: UUID

    data_labels: tuple[Sensitivity, ...]

    author: Author | None = None

    declared_at: datetime

    @field_validator("data_labels")
    @classmethod
    def order_data_labels(
        cls,
        data_labels: tuple[Sensitivity, ...],
    ) -> tuple[Sensitivity, ...]:
        """Keep labels from public to restricted, each named once, at least one of them."""

        if not data_labels:
            raise ValueError("A tool's data labels name at least one label.")

        if len(set(data_labels)) != len(data_labels):
            raise ValueError("A tool's data labels name each label once.")

        return tuple(sorted(data_labels, key=lambda label: label.rank))


DataLabelsFrom = Literal["policy", "implementation", "undeclared"]
"""What says which labels an implementation may be given."""

TOOL_POLICY_HINT: Final = (
    "If it may, declare so with `azathoth tool policy {implementation} --data-labels {labels}`; "
    "otherwise choose a tool that may."
)
"""How a refusal says to let a tool be given data of a label."""


class RefusedSideEffect(BaseModel):
    """One side effect this instance runs no tool to do, who refused it, and when."""

    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
    )

    side_effect: SideEffect

    author: Author | None = None

    refused_at: datetime


SIDE_EFFECT_ALLOW_HINT: Final = (
    "Allow it with `azathoth tool allow --side-effects {effects}`, or choose a tool that does not."
)
"""How a refusal says to let a tool run that does what the instance refuses."""


def tool_side_effect_refusal(
    *,
    tool: str,
    implementation: ToolImplementation,
    refused: frozenset[SideEffect],
) -> str | None:
    """Return why a tool may not run where some side effects are refused, or None when it may."""

    doing = tuple(effect for effect in implementation.side_effects_in_effect if effect in refused)

    if not doing:
        return None

    listed = _listed(doing, "or")
    why = (
        "it does not declare what it does, so it may do anything"
        if implementation.side_effects is None
        else f"it declares it may {_listed(doing, 'and')}"
    )

    return (
        f"Tool {tool} (implementation {implementation.id}) may {listed}, which this instance "
        f"refuses: {why}. " + SIDE_EFFECT_ALLOW_HINT.format(effects=",".join(doing))
    )


def _listed(
    names: tuple[str, ...],
    conjunction: str,
) -> str:
    """Return names as English: "a, b and c"."""

    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} {conjunction} {names[-1]}"


def tool_data_refusal(
    *,
    tool: str,
    implementation_id: UUID,
    labels: tuple[Sensitivity, ...],
    labels_from: DataLabelsFrom,
    label: Sensitivity,
) -> str:
    """Return why a tool may not be given data of a label, and how to let it (ADR 0163)."""

    given = " and ".join(
        [", ".join(each.value for each in labels[:-1]), labels[-1].value]
        if len(labels) > 1
        else [labels[0].value]
    )
    why = {
        "undeclared": (
            f"it does not declare the labels it may be given, so it may be given only {given} data."
        ),
        "implementation": f"it declares it may be given only {given} data.",
        "policy": f"this instance declares it may be given only {given} data.",
    }[labels_from]
    allowed = ",".join(each.value for each in sorted({*labels, label}, key=lambda each: each.rank))

    return (
        f"Tool {tool} (implementation {implementation_id}) may not be given {label.value} "
        f"data: {why} " + TOOL_POLICY_HINT.format(implementation=implementation_id, labels=allowed)
    )


def data_labels_in_effect(
    implementation: ToolImplementation,
    policy: ToolDataLabelPolicy | None,
) -> tuple[Sensitivity, ...]:
    """Return the labels an implementation may be given: the operator's, else its own."""

    return implementation.data_labels_in_effect if policy is None else policy.data_labels


class ToolPolicyRepository(Protocol):
    """Where an instance keeps what its operator declares of its tools."""

    def declare_data_labels(
        self,
        implementation_id: UUID,
        data_labels: tuple[Sensitivity, ...],
        *,
        author: Author | None = None,
    ) -> ToolDataLabelPolicy:
        """Declare the labels one implementation may be given, replacing any earlier.

        Raises:
            ValueError: The labels name none, or one twice.
        """

        ...

    def data_label_policy(
        self,
        implementation_id: UUID,
    ) -> ToolDataLabelPolicy | None:
        """Return what was declared of one implementation's labels, if anything stands."""

        ...

    def clear_data_labels(
        self,
        implementation_id: UUID,
    ) -> bool:
        """Clear what was declared of one implementation's labels; return whether anything was."""

        ...

    def data_label_policies(
        self,
    ) -> tuple[ToolDataLabelPolicy, ...]:
        """Return what was declared of every implementation's labels, by implementation."""

        ...

    def refuse_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
        *,
        author: Author | None = None,
    ) -> tuple[RefusedSideEffect, ...]:
        """Refuse side effects, keeping who refused those already refused; return every refusal."""

        ...

    def allow_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
    ) -> tuple[RefusedSideEffect, ...]:
        """Allow side effects again; return every refusal that remains."""

        ...

    def refused_side_effects(
        self,
    ) -> tuple[RefusedSideEffect, ...]:
        """Return every side effect this instance refuses, in the order they are listed."""

        ...


class InMemoryToolPolicyRepository:
    """Keep what an operator declares of tools in memory."""

    def __init__(self) -> None:
        self._data_labels: dict[UUID, ToolDataLabelPolicy] = {}
        self._refused: dict[SideEffect, RefusedSideEffect] = {}

    def declare_data_labels(
        self,
        implementation_id: UUID,
        data_labels: tuple[Sensitivity, ...],
        *,
        author: Author | None = None,
    ) -> ToolDataLabelPolicy:
        """Declare the labels one implementation may be given, replacing any earlier."""

        policy = ToolDataLabelPolicy(
            implementation_id=implementation_id,
            data_labels=data_labels,
            author=author,
            declared_at=datetime.now(UTC),
        )
        self._data_labels[implementation_id] = policy

        return policy

    def data_label_policy(
        self,
        implementation_id: UUID,
    ) -> ToolDataLabelPolicy | None:
        """Return what was declared of one implementation's labels, if anything stands."""

        return self._data_labels.get(implementation_id)

    def clear_data_labels(
        self,
        implementation_id: UUID,
    ) -> bool:
        """Clear what was declared of one implementation's labels; return whether anything was."""

        return self._data_labels.pop(implementation_id, None) is not None

    def data_label_policies(
        self,
    ) -> tuple[ToolDataLabelPolicy, ...]:
        """Return what was declared of every implementation's labels, by implementation."""

        return tuple(
            policy for _, policy in sorted(self._data_labels.items(), key=lambda item: str(item[0]))
        )

    def refuse_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
        *,
        author: Author | None = None,
    ) -> tuple[RefusedSideEffect, ...]:
        """Refuse side effects, keeping who refused those already refused; return every refusal."""

        now = datetime.now(UTC)

        for effect in side_effects:
            self._refused.setdefault(
                effect, RefusedSideEffect(side_effect=effect, author=author, refused_at=now)
            )

        return self.refused_side_effects()

    def allow_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
    ) -> tuple[RefusedSideEffect, ...]:
        """Allow side effects again; return every refusal that remains."""

        for effect in side_effects:
            self._refused.pop(effect, None)

        return self.refused_side_effects()

    def refused_side_effects(
        self,
    ) -> tuple[RefusedSideEffect, ...]:
        """Return every side effect this instance refuses, in the order they are listed."""

        return tuple(self._refused[effect] for effect in SIDE_EFFECTS if effect in self._refused)


class SqlToolPolicyRepository:
    """Keep what an operator declares of tools in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(TOOL_POLICY_TABLES)

    def declare_data_labels(
        self,
        implementation_id: UUID,
        data_labels: tuple[Sensitivity, ...],
        *,
        author: Author | None = None,
    ) -> ToolDataLabelPolicy:
        """Declare the labels one implementation may be given, replacing any earlier."""

        policy = ToolDataLabelPolicy(
            implementation_id=implementation_id,
            data_labels=data_labels,
            author=author,
            declared_at=datetime.now(UTC),
        )

        with self._database.transaction() as session:
            session.execute(
                "DELETE FROM tool_data_label_policies WHERE implementation_id = ?",
                (str(implementation_id),),
            )
            session.execute(
                """
                INSERT INTO tool_data_label_policies (
                    implementation_id,
                    data_labels,
                    author_name,
                    author_email,
                    declared_at
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    str(implementation_id),
                    json.dumps([label.value for label in policy.data_labels]),
                    None if author is None else author.name,
                    None if author is None else author.email,
                    policy.declared_at.isoformat(),
                ),
            )

        return policy

    def data_label_policy(
        self,
        implementation_id: UUID,
    ) -> ToolDataLabelPolicy | None:
        """Return what was declared of one implementation's labels, if anything stands."""

        with self._database.transaction(read_only=True) as session:
            row = session.fetchone(
                """
                SELECT implementation_id, data_labels, author_name, author_email, declared_at
                FROM tool_data_label_policies
                WHERE implementation_id = ?
                """,
                (str(implementation_id),),
            )

        return None if row is None else _policy(row)

    def clear_data_labels(
        self,
        implementation_id: UUID,
    ) -> bool:
        """Clear what was declared of one implementation's labels; return whether anything was."""

        with self._database.transaction() as session:
            cleared = session.execute(
                "DELETE FROM tool_data_label_policies WHERE implementation_id = ?",
                (str(implementation_id),),
            )

        return cleared > 0

    def data_label_policies(
        self,
    ) -> tuple[ToolDataLabelPolicy, ...]:
        """Return what was declared of every implementation's labels, by implementation."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT implementation_id, data_labels, author_name, author_email, declared_at
                FROM tool_data_label_policies
                ORDER BY implementation_id
                """
            )

        return tuple(_policy(row) for row in rows)

    def refuse_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
        *,
        author: Author | None = None,
    ) -> tuple[RefusedSideEffect, ...]:
        """Refuse side effects, keeping who refused those already refused; return every refusal."""

        refused_at = datetime.now(UTC).isoformat()

        with self._database.transaction() as session:
            held = {
                row[0]
                for row in session.fetchall("SELECT side_effect FROM tool_refused_side_effects")
            }

            for effect in dict.fromkeys(side_effects):
                if effect in held:
                    continue

                session.execute(
                    """
                    INSERT INTO tool_refused_side_effects (
                        side_effect,
                        author_name,
                        author_email,
                        refused_at
                    )
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        effect,
                        None if author is None else author.name,
                        None if author is None else author.email,
                        refused_at,
                    ),
                )

        return self.refused_side_effects()

    def allow_side_effects(
        self,
        side_effects: tuple[SideEffect, ...],
    ) -> tuple[RefusedSideEffect, ...]:
        """Allow side effects again; return every refusal that remains."""

        with self._database.transaction() as session:
            for effect in side_effects:
                session.execute(
                    "DELETE FROM tool_refused_side_effects WHERE side_effect = ?", (effect,)
                )

        return self.refused_side_effects()

    def refused_side_effects(
        self,
    ) -> tuple[RefusedSideEffect, ...]:
        """Return every side effect this instance refuses, in the order they are listed."""

        with self._database.transaction(read_only=True) as session:
            rows = session.fetchall(
                """
                SELECT side_effect, author_name, author_email, refused_at
                FROM tool_refused_side_effects
                """
            )

        found = {refusal.side_effect: refusal for refusal in map(_refusal, rows)}

        return tuple(found[effect] for effect in SIDE_EFFECTS if effect in found)


class SQLiteToolPolicyRepository(SqlToolPolicyRepository):
    """Keep what an operator declares of tools in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


def _policy(
    row: Row,
) -> ToolDataLabelPolicy:
    """Return the policy one row holds."""

    name, email = row[2], row[3]

    return ToolDataLabelPolicy(
        implementation_id=UUID(
            require_text(row[0], "A tool policy's implementation was not text.")
        ),
        data_labels=tuple(
            Sensitivity(label)
            for label in json.loads(require_text(row[1], "A tool policy's labels were not text."))
        ),
        author=(
            None
            if name is None
            else Author(
                name=require_text(name, "A tool policy's author name was not text."),
                email=(
                    None
                    if email is None
                    else require_text(email, "A tool policy's author email was not text.")
                ),
            )
        ),
        declared_at=datetime.fromisoformat(
            require_text(row[4], "A tool policy's declaration time was not text.")
        ),
    )


def _refusal(
    row: Row,
) -> RefusedSideEffect:
    """Return the refusal one row holds."""

    name, email = row[1], row[2]

    return RefusedSideEffect.model_validate(
        {
            "side_effect": require_text(row[0], "A refused side effect was not text."),
            "author": (
                None
                if name is None
                else Author(
                    name=require_text(name, "A refusal's author name was not text."),
                    email=(
                        None
                        if email is None
                        else require_text(email, "A refusal's author email was not text.")
                    ),
                )
            ),
            "refused_at": datetime.fromisoformat(
                require_text(row[3], "A refusal's time was not text.")
            ),
        }
    )


def declared_tool_data_labels(
    policies: ToolPolicyRepository,
) -> dict[UUID, tuple[Sensitivity, ...]]:
    """Return the labels this instance declares each implementation may be given, by its ID."""

    return {
        policy.implementation_id: policy.data_labels for policy in policies.data_label_policies()
    }


def refused_tool_side_effects(
    policies: ToolPolicyRepository,
) -> frozenset[SideEffect]:
    """Return the side effects this instance refuses tools do."""

    return frozenset(refusal.side_effect for refusal in policies.refused_side_effects())
