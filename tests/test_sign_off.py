"""Tests for the check that every commit in a pull request is signed off (the DCO).

Each test makes a throwaway repository, commits to it as one author or
another, and runs the checker over a range of it, as CI does over a pull
request's commits.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

CHECKER = Path(__file__).parents[1] / ".github" / "scripts" / "check_sign_off.py"

ERIS = ("Eris Discordia Montano", "eris@example.com")
JAY = ("Jay Example", "jay@example.com")
DEPENDABOT = ("dependabot[bot]", "49699333+dependabot[bot]@users.noreply.github.com")


def git(
    repository: Path,
    *arguments: str,
    author: tuple[str, str] = ERIS,
) -> str:
    """Run git in the repository as the author given, ignoring the user's own settings."""

    name, email = author
    environment = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(repository / ".no-global-config"),
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": email,
    }
    completed = subprocess.run(
        (
            "git",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "init.defaultBranch=main",
            *arguments,
        ),
        cwd=repository,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )

    return completed.stdout.strip()


def commit(
    repository: Path,
    subject: str,
    *,
    author: tuple[str, str] = ERIS,
    signed_off_by: tuple[str, str] | None = None,
) -> str:
    """Commit a file of its own, signed off by whom is given; return its SHA."""

    path = f"{subject.lower().replace(' ', '-')}.txt"
    (repository / path).write_text(f"{subject}\n", encoding="utf-8", newline="\n")
    git(repository, "add", path, author=author)
    message = subject

    if signed_off_by is not None:
        name, email = signed_off_by
        message = f"{subject}\n\nSigned-off-by: {name} <{email}>"

    git(repository, "commit", "-q", "-m", message, author=author)

    return git(repository, "rev-parse", "HEAD")


@pytest.fixture
def repository(
    tmp_path: Path,
) -> Path:
    """Return a repository whose first commit, the base of every range, is unsigned."""

    git(tmp_path, "init", "-q")
    commit(tmp_path, "Start")

    return tmp_path


def check(
    repository: Path,
    revision_range: str,
) -> subprocess.CompletedProcess[str]:
    """Run the checker over a range of the repository, as CI does."""

    return subprocess.run(
        (sys.executable, str(CHECKER), revision_range),
        cwd=repository,
        env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def branch(
    repository: Path,
) -> str:
    """Start a branch from the base, and return the range of its commits."""

    git(repository, "switch", "-q", "-c", "change")

    return "main..change"


def test_a_commit_signed_off_by_its_author_passes(
    repository: Path,
) -> None:
    span = branch(repository)
    commit(repository, "Add a tool", signed_off_by=ERIS)

    checked = check(repository, span)

    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == "1 commit is signed off by its author.\n"
    assert checked.stderr == ""


def test_an_unsigned_commit_fails_and_is_named(
    repository: Path,
) -> None:
    span = branch(repository)
    unsigned = commit(repository, "Add a tool")

    checked = check(repository, span)

    assert checked.returncode == 1
    assert checked.stdout == ""
    assert checked.stderr.splitlines()[0] == (f"{unsigned[:12]} Add a tool: no Signed-off-by line.")
    assert "Not signed off by their authors: 1 of 1 commit." in checked.stderr
    assert "git commit --amend -s" in checked.stderr
    assert "git rebase --signoff" in checked.stderr


def test_a_commit_signed_off_by_someone_else_fails(
    repository: Path,
) -> None:
    span = branch(repository)
    borrowed = commit(repository, "Add a tool", author=JAY, signed_off_by=ERIS)

    checked = check(repository, span)

    assert checked.returncode == 1
    assert checked.stderr.splitlines()[0] == (
        f"{borrowed[:12]} Add a tool: signed off by eris@example.com, "
        "not by its author, jay@example.com."
    )


def test_an_author_may_sign_off_in_another_case(
    repository: Path,
) -> None:
    span = branch(repository)
    commit(repository, "Add a tool", author=JAY, signed_off_by=("Jay", "JAY@Example.com"))

    assert check(repository, span).returncode == 0


def test_a_commit_signed_off_by_several_passes_when_one_is_its_author(
    repository: Path,
) -> None:
    span = branch(repository)
    (repository / "notes.txt").write_text("both\n", encoding="utf-8", newline="\n")
    git(repository, "add", "notes.txt", author=JAY)
    git(
        repository,
        "commit",
        "-q",
        "-m",
        "Add a tool\n\n"
        "Signed-off-by: Eris <eris@example.com>\n"
        "Signed-off-by: Jay <jay@example.com>",
        author=JAY,
    )

    assert check(repository, span).returncode == 0


def test_every_bad_commit_is_named_and_good_ones_are_not(
    repository: Path,
) -> None:
    span = branch(repository)
    first = commit(repository, "First")
    commit(repository, "Second", signed_off_by=ERIS)
    third = commit(repository, "Third", author=JAY)

    checked = check(repository, span)
    named = [
        line.split(" ", 1)[0]
        for line in checked.stderr.splitlines()
        if not line.startswith("Not signed off")
    ]

    assert checked.returncode == 1
    assert named == [first[:12], third[:12]]
    assert "Not signed off by their authors: 2 of 3 commits." in checked.stderr


def test_a_merge_commit_is_not_checked(
    repository: Path,
) -> None:
    span = branch(repository)
    commit(repository, "Add a tool", signed_off_by=ERIS)
    git(repository, "switch", "-q", "main")
    commit(repository, "Meanwhile on main", signed_off_by=ERIS)
    git(repository, "switch", "-q", "change")
    git(repository, "merge", "-q", "--no-ff", "--no-edit", "main")

    checked = check(repository, span)

    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == "1 commit is signed off by its author.\n"


def test_dependabots_commits_are_not_checked(
    repository: Path,
) -> None:
    span = branch(repository)
    commit(repository, "Bump a dependency", author=DEPENDABOT)

    checked = check(repository, span)

    assert checked.returncode == 0, checked.stderr
    assert checked.stdout == "No commit needs signing off.\n"


def test_an_empty_range_passes(
    repository: Path,
) -> None:
    span = branch(repository)

    checked = check(repository, span)

    assert checked.returncode == 0
    assert checked.stdout == "No commit needs signing off.\n"


def test_it_names_the_range_it_takes(
    repository: Path,
) -> None:
    checked = subprocess.run(
        (sys.executable, str(CHECKER)),
        cwd=repository,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )

    assert checked.returncode == 2
    assert checked.stderr == "Usage: check_sign_off.py BASE..HEAD\n"
