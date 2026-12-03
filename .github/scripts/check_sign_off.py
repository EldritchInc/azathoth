"""Check that every commit in a range is signed off by its author (the DCO).

A contributor certifies the Developer Certificate of Origin by adding a
`Signed-off-by:` line with their own name and email to each commit, as
`git commit -s` does. CI runs this over a pull request's commits:

    python .github/scripts/check_sign_off.py BASE..HEAD

A merge commit records no change of its own, and Dependabot cannot sign
off, so neither is checked. A commit passes when one of its sign-offs names
its author's email, in any case. Each commit that does not is named, and
the check fails.
"""

import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

EXEMPT_AUTHORS: Final = frozenset({"dependabot[bot]"})
"""Authors whose commits are not checked: bots that cannot sign off."""

FIELD: Final = "\x1f"
"""What separates one field of a commit from the next in what git prints."""

RECORD: Final = "\x1e"
"""What ends one commit in what git prints."""

TRAILER: Final = "\x1d"
"""What separates one sign-off from the next."""

FORMAT: Final = (
    "%H%x1f%an%x1f%ae%x1f%P%x1f%s%x1f%(trailers:key=Signed-off-by,valueonly,separator=%x1d)%x1e"
)
"""What git prints of each commit: SHA, author, email, parents, subject, sign-offs."""

HOW_TO_FIX: Final = (
    "Sign off the last commit with git commit --amend -s, or every commit of the "
    "branch with git rebase --signoff main, then push again with --force-with-lease. "
    "CONTRIBUTING.md says what signing off certifies."
)


@dataclass(frozen=True)
class Commit:
    """One commit, as far as signing it off goes."""

    sha: str
    author: str
    email: str
    parents: int
    subject: str
    sign_offs: tuple[str, ...]


def commits(
    revision_range: str,
) -> tuple[Commit, ...]:
    """Return the commits of a range, oldest first."""

    printed = subprocess.run(
        ("git", "log", "--reverse", f"--format={FORMAT}", revision_range),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    found = []

    for record in printed.split(RECORD):
        if not record.strip():
            continue

        sha, author, email, parents, subject, sign_offs = record.strip("\n").split(FIELD)
        found.append(
            Commit(
                sha=sha,
                author=author,
                email=email,
                parents=len(parents.split()),
                subject=subject,
                sign_offs=tuple(each for each in sign_offs.strip().split(TRAILER) if each),
            )
        )

    return tuple(found)


def email_of(
    sign_off: str,
) -> str:
    """Return the email a sign-off names, `Name <email>`, or the whole line without one."""

    if "<" in sign_off and sign_off.rstrip().endswith(">"):
        return sign_off.rsplit("<", 1)[1].rstrip()[:-1].strip()

    return sign_off.strip()


def checked(
    found: Sequence[Commit],
) -> tuple[Commit, ...]:
    """Return the commits that need signing off: neither merges nor a bot's."""

    return tuple(
        commit for commit in found if commit.parents < 2 and commit.author not in EXEMPT_AUTHORS
    )


def problem(
    commit: Commit,
) -> str | None:
    """Return why a commit is not signed off by its author, or None when it is."""

    named = f"{commit.sha[:12]} {commit.subject}"

    if not commit.sign_offs:
        return f"{named}: no Signed-off-by line."

    emails = [email_of(sign_off) for sign_off in commit.sign_offs]

    if commit.email.casefold() in (email.casefold() for email in emails):
        return None

    return f"{named}: signed off by {', '.join(emails)}, not by its author, {commit.email}."


def main(
    arguments: Sequence[str],
) -> int:
    """Check a range given as `BASE..HEAD`; return 0 when every commit is signed off."""

    if len(arguments) != 1:
        print("Usage: check_sign_off.py BASE..HEAD", file=sys.stderr)

        return 2

    needing = checked(commits(arguments[0]))

    if not needing:
        print("No commit needs signing off.")

        return 0

    problems = [found for found in (problem(commit) for commit in needing) if found]

    if not problems:
        print(
            "1 commit is signed off by its author."
            if len(needing) == 1
            else f"{len(needing)} commits are signed off by their authors."
        )

        return 0

    for found in problems:
        print(found, file=sys.stderr)

    print(
        f"Not signed off by their authors: {len(problems)} of {len(needing)} "
        f"commit{'' if len(needing) == 1 else 's'}. {HOW_TO_FIX}",
        file=sys.stderr,
    )

    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
