"""Tests for `azathoth agent grant`, `revoke` and `grants` (ADR 0175)."""

import json
from pathlib import Path

import pytest

from azathoth import api
from tests.cli.test_agent_commands import database, said

__all__ = ["database"]

READER = "c1750000-0000-4000-8000-000000000a01"

READ = "c1750000-0000-4000-8000-000000000a02"


def test_a_grant_is_given_shown_and_revoked(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    said(capsys, "agent", "create", "Courier", "--id", READER)
    said(capsys, "agent", "create", "Archivist", "--id", READ)

    assert said(capsys, "agent", "grant", READER, "--reads", READ, "--reason", "digests") == (
        0,
        f"Agent {READER} may read the slice of agent {READ}.\n",
        "",
    )

    status, shown, _ = said(capsys, "agent", "grants", READER)
    lines = shown.splitlines()

    assert status == 0
    assert lines[0] == f"Grants of agent {READER}:"
    assert lines[1] == "Reads:"
    assert lines[2].startswith(f"  {READ}  (granted ")
    assert lines[2].endswith(": digests")
    assert lines[3] == "Read by: none"

    _, as_json, _ = said(capsys, "agent", "grants", READ, "--output", "json")

    assert [grant["reader_id"] for grant in json.loads(as_json)["read_by"]] == [READER]

    assert said(capsys, "agent", "revoke", READER, "--reads", READ) == (
        0,
        f"Agent {READER} may no longer read the slice of agent {READ}.\n",
        "",
    )
    assert said(capsys, "agent", "revoke", READER, "--reads", READ) == (
        1,
        "",
        f"Agent {READER} may not read the slice of agent {READ}, so nothing is revoked.\n",
    )


def test_a_grant_of_an_agent_that_does_not_exist_is_refused(
    database: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with api.open(database) as instance:
        reader = instance.agents.create("Courier")

    assert said(capsys, "agent", "grant", str(reader.id), "--reads", READ) == (
        1,
        "",
        f"No agent has ID {READ}.\n",
    )
