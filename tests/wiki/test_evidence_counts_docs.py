"""Tests that ADR 0166, the READMEs and the changelog say how evidence seen again is kept.

Each names what the code does: the tables it keeps evidence and keys in,
what names evidence and a submission, and what `azathoth wiki submit` says
when it made a submission again, word for word.
"""

import re
from datetime import timedelta
from pathlib import Path
from uuid import UUID

from azathoth import api
from azathoth.cli.wiki_commands import render_submitted
from azathoth.wiki import Receipt, evidence_digest, evidence_identity, submission_identity
from tests.wiki.test_wiki_shapes import GIVEN, verdict

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0166-keep-evidence-seen-again-once-and-count-it.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0166-keep-evidence-seen-again-once-and-count-it.md"
)

WIKI = ROOT / "src" / "azathoth" / "wiki" / "README.md"

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

CHANGELOG = ROOT / "CHANGELOG.md"

TABLES = ("wiki_evidence", "wiki_submission_keys")
"""The tables ADR 0166 added."""

SUBMISSION = UUID("c1660000-0000-4000-8000-000000000501")


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def made_again() -> str:
    """Return what `azathoth wiki submit` says making an accepted submission a third time."""

    waiting = Receipt.waiting(SUBMISSION, GIVEN)
    decided = Receipt.decided(waiting, verdict(), GIVEN + timedelta(hours=1))

    return render_submitted(
        api.WikiReceipt(receipt=decided, sensitivity=None, times_submitted=3)
    ).replace(str(SUBMISSION), "<SUBMISSION_ID>")


def test_the_decision_is_accepted_indexed_and_amends_0165() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    amended = "\n- Status: Accepted; amended by ADR 0166, ADR 0167, ADR 0169, ADR 0170, ADR 0172\n"

    assert amended in (ADRS / "0165-give-workflows-the-mechanics-of-a-wiki.md").read_text(
        encoding="utf-8"
    )
    assert "This amends ADR 0165" in flat(ADR)


def test_the_decision_names_the_tables_it_adds() -> None:
    decision = flat(ADR)

    for name in TABLES:
        assert f"`{name}`" in decision, name


def test_the_decision_and_the_command_line_quote_what_submit_says() -> None:
    said = made_again()

    assert said == ("Submitted <SUBMISSION_ID> again; it has been made 3 times, and was accepted.")
    assert f"  {said}\n" in ADR.read_text(encoding="utf-8")
    assert f"```text\n{said}\n```" in CLI.read_text(encoding="utf-8")
    assert said in flat(CHANGELOG)


def test_the_wiki_readme_names_what_names_evidence_and_submissions() -> None:
    readme = flat(WIKI)

    for named in (evidence_identity, submission_identity, evidence_digest):
        assert f"`{named.__name__}`" in readme, named.__name__

    assert "`EvidenceSighting`" in readme
    assert "`resubmitted`" in readme
    assert f"(../../../docs/adrs/{ADR.name})" in readme


def test_the_changelog_and_the_decision_give_the_same_footprint() -> None:
    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]
    entry = re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])

    assert f"[ADR 0166]({ADR_URL})" in entry

    for size in ("2,452 KiB", "356 KiB"):
        assert size in entry, size
        assert size in flat(ADR), size
