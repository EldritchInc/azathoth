"""Who may see which evidence: compartments a reader holds, and the label it may be given.

Evidence is filed in compartments the submitting workflow names. A reader
holds some: a run holds the compartment of the caller who started its tree,
the ones the instance granted that caller, and `everyone`, which every
reader holds. Evidence is visible to a reader that holds one of its
compartments and may be given its label: a run is given no evidence more
sensitive than its own label, and unlabelled evidence is internal. A reader
with `read_wiki_evidence` sees every compartment, of any label.

Everything a reader is shown is worked out from the evidence it may see: a
submission shows only its visible evidence, a claim none of whose evidence
is visible is not shown, and what stands is worked out from the claims that
are. The engine reads no meaning into a compartment's name (ADR 0165).
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Final, Protocol

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from azathoth.context import Caller
from azathoth.persistence import Database, IntegrityError, SQLiteDatabase, require_text
from azathoth.providers.models import SortedFrozenSet
from azathoth.revisions import json_digest
from azathoth.sensitivity import Sensitivity, effective_sensitivity
from azathoth.wiki.shapes import MAX_COMPARTMENT_LENGTH, RecordedEvidence
from azathoth.wiki.storage import WIKI_TABLES, SubmissionRecord, WikiConflictError

EVERYONE_COMPARTMENT: Final = "everyone"
"""The compartment every reader holds: evidence filed in it is anyone's to see."""

CALLER_COMPARTMENT_PREFIX: Final = "caller:"
"""What begins the compartment of a caller: `caller:` and their principal."""


def caller_compartment(
    caller: Caller,
) -> str:
    """Return the compartment a caller holds as their own."""

    return f"{CALLER_COMPARTMENT_PREFIX}{caller.principal}"


class Reader(BaseModel):
    """Who reads the wiki: the compartments they hold, and the most sensitive label they may see.

    `everything` holds every compartment; a `ceiling` of None may be given
    any label.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    compartments: SortedFrozenSet[str] = frozenset({EVERYONE_COMPARTMENT})
    everything: bool = False
    ceiling: Sensitivity | None = None

    @classmethod
    def anyone(
        cls,
    ) -> "Reader":
        """Return a reader that sees everything: one allowed `read_wiki_evidence`."""

        return cls(everything=True)

    @property
    def view(
        self,
    ) -> str:
        """Return what a weight for this reader is kept under: empty for one that sees all."""

        if self.everything and self.ceiling is None:
            return ""

        compartments: JsonValue = None if self.everything else list(sorted(self.compartments))
        ceiling: JsonValue = None if self.ceiling is None else self.ceiling.value

        return json_digest({"compartments": compartments, "ceiling": ceiling})

    def may_see(
        self,
        compartments: Iterable[str],
        sensitivity: Sensitivity | None,
    ) -> bool:
        """Return whether this reader may see what is filed in compartments under a label.

        Unlabelled is internal. Evidence and the mutable context's values are
        seen alike, so one grant decides who may read both (ADR 0172).
        """

        if self.ceiling is not None:
            label = effective_sensitivity(sensitivity)

            if label.rank > self.ceiling.rank:
                return False

        return self.everything or any(
            compartment in self.compartments for compartment in compartments
        )

    def sees(
        self,
        recorded: RecordedEvidence,
    ) -> bool:
        """Return whether this reader may see an item of evidence."""

        return self.may_see(recorded.evidence.compartments, recorded.sensitivity)

    def visible(
        self,
        evidence: tuple[RecordedEvidence, ...],
    ) -> tuple[RecordedEvidence, ...]:
        """Return the items of evidence this reader may see, in order."""

        return tuple(item for item in evidence if self.sees(item))

    def project(
        self,
        record: SubmissionRecord,
    ) -> SubmissionRecord | None:
        """Return a submission as this reader is shown it, or None when none of it is visible."""

        visible = self.visible(record.evidence)

        if not visible:
            return None

        if len(visible) == len(record.evidence):
            return record

        data = record.model_dump(mode="json")
        data["evidence"] = [item.model_dump(mode="json") for item in visible]
        data["submission"]["evidence"] = [item.evidence.model_dump(mode="json") for item in visible]

        return SubmissionRecord.model_validate(data)


def run_reader(
    caller: Caller | None,
    granted: frozenset[str],
    label: Sensitivity | None,
) -> Reader:
    """Return what a run reads as: its caller's compartment and grants, under its label."""

    held = {EVERYONE_COMPARTMENT, *granted}

    if caller is not None:
        held.add(caller_compartment(caller))

    return Reader(compartments=frozenset(held), ceiling=effective_sensitivity(label))


class CompartmentGrant(BaseModel):
    """A compartment the instance granted a principal, by whom and when."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    principal: str = Field(min_length=1)
    compartment: str = Field(min_length=1, max_length=MAX_COMPARTMENT_LENGTH)
    granted_by: str | None = None
    granted_at: AwareDatetime


class CompartmentGrants(Protocol):
    """Keep the compartments the instance granted each principal."""

    def grant(
        self,
        grant: CompartmentGrant,
    ) -> CompartmentGrant:
        """Keep a grant, or return the one already kept for the principal and compartment."""

        ...

    def revoke(
        self,
        principal: str,
        compartment: str,
    ) -> None:
        """Remove a grant.

        Raises:
            WikiConflictError: The principal holds no such grant.
        """

        ...

    def grants(
        self,
        principal: str | None = None,
    ) -> tuple[CompartmentGrant, ...]:
        """Return the grants of one principal, or of all, by principal and compartment."""

        ...


def granted(
    grants: CompartmentGrants,
    principal: str,
) -> frozenset[str]:
    """Return the compartments the instance granted a principal."""

    return frozenset(grant.compartment for grant in grants.grants(principal))


class InMemoryCompartmentGrants:
    """Keep grants in memory, for one process."""

    def __init__(self) -> None:
        self._grants: dict[tuple[str, str], CompartmentGrant] = {}

    def grant(
        self,
        grant: CompartmentGrant,
    ) -> CompartmentGrant:
        """Keep a grant, or return the one already kept."""

        return self._grants.setdefault((grant.principal, grant.compartment), grant)

    def revoke(
        self,
        principal: str,
        compartment: str,
    ) -> None:
        """Remove a grant."""

        if self._grants.pop((principal, compartment), None) is None:
            raise WikiConflictError(f"{principal!r} holds no grant of {compartment!r}.")

    def grants(
        self,
        principal: str | None = None,
    ) -> tuple[CompartmentGrant, ...]:
        """Return the grants of one principal, or of all."""

        return tuple(
            grant
            for key, grant in sorted(self._grants.items())
            if principal is None or key[0] == principal
        )


class SqlCompartmentGrants:
    """Keep grants in either database."""

    def __init__(
        self,
        database: Database,
    ) -> None:
        self._database = database
        database.prepare(WIKI_TABLES)

    def grant(
        self,
        grant: CompartmentGrant,
    ) -> CompartmentGrant:
        """Keep a grant, or return the one already kept."""

        with self._database.transaction(lock="wiki_grants") as session:
            kept = session.fetchone(
                "SELECT document FROM wiki_grants WHERE principal = ? AND compartment = ?",
                (grant.principal, grant.compartment),
            )

            if kept is not None:
                return CompartmentGrant.model_validate_json(require_text(kept[0], "A grant."))

            try:
                session.execute(
                    """
                    INSERT INTO wiki_grants (principal, compartment, granted_at, document)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        grant.principal,
                        grant.compartment,
                        grant.granted_at.isoformat(),
                        grant.model_dump_json(),
                    ),
                )
            except IntegrityError as exc:
                raise WikiConflictError("The grant was kept while it was being kept.") from exc

        return grant

    def revoke(
        self,
        principal: str,
        compartment: str,
    ) -> None:
        """Remove a grant."""

        with self._database.transaction(lock="wiki_grants") as session:
            if (
                session.fetchone(
                    "SELECT principal FROM wiki_grants WHERE principal = ? AND compartment = ?",
                    (principal, compartment),
                )
                is None
            ):
                raise WikiConflictError(f"{principal!r} holds no grant of {compartment!r}.")

            session.execute(
                "DELETE FROM wiki_grants WHERE principal = ? AND compartment = ?",
                (principal, compartment),
            )

    def grants(
        self,
        principal: str | None = None,
    ) -> tuple[CompartmentGrant, ...]:
        """Return the grants of one principal, or of all."""

        with self._database.transaction(read_only=True) as session:
            rows = (
                session.fetchall("SELECT document FROM wiki_grants")
                if principal is None
                else session.fetchall(
                    "SELECT document FROM wiki_grants WHERE principal = ?", (principal,)
                )
            )

        found = (
            CompartmentGrant.model_validate_json(require_text(row[0], "A grant.")) for row in rows
        )

        return tuple(sorted(found, key=lambda grant: (grant.principal, grant.compartment)))


class SQLiteCompartmentGrants(SqlCompartmentGrants):
    """Keep grants in a SQLite database."""

    def __init__(
        self,
        database: str | Path,
    ) -> None:
        super().__init__(SQLiteDatabase(database))


__all__ = [
    "CALLER_COMPARTMENT_PREFIX",
    "EVERYONE_COMPARTMENT",
    "CompartmentGrant",
    "CompartmentGrants",
    "InMemoryCompartmentGrants",
    "Reader",
    "SQLiteCompartmentGrants",
    "SqlCompartmentGrants",
    "caller_compartment",
    "granted",
    "run_reader",
]
