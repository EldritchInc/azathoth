"""Tests that ADR 0167, the READMEs and the changelog say how a page is worked out.

Each names what the code does: how a link and a topic are claimed, how deep
topics are walked, what a remote asks for a page or topic of restricted
evidence, and a summary of a page, word for word.
"""

import re
from pathlib import Path

from azathoth.api.calls import RESTRICTED_PAGE, RESTRICTED_TOPIC
from azathoth.wiki import (
    MAX_TOPIC_DEPTH,
    TOPIC_SCOPE_PREFIX,
    InMemoryRunMemory,
    InMemoryWikiRepository,
    page_of,
    reached_members,
    reached_topics,
    render_summary,
    topic_scope,
)
from tests.wiki.test_wiki_pages import COMMUTES, EVERYTHING, NOW, accepted, claim
from tests.wiki.test_wiki_shapes import SUBJECT
from tests.wiki.test_wiki_storage import PARK, ROUTE

ROOT = Path(__file__).parents[2]

ADRS = ROOT / "docs" / "adrs"

ADR = ADRS / "0167-work-out-pages-links-and-topics-from-claims.md"

ADR_URL = (
    "https://github.com/EldritchInc/azathoth/blob/main/docs/adrs/"
    "0167-work-out-pages-links-and-topics-from-claims.md"
)

WIKI = ROOT / "src" / "azathoth" / "wiki" / "README.md"

CLI = ROOT / "src" / "azathoth" / "cli" / "README.md"

CHANGELOG = ROOT / "CHANGELOG.md"


def flat(
    path: Path,
) -> str:
    """Return a document with its lines joined, as prose reads across them."""

    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8"))


def summary() -> str:
    """Return the summary of the route, which passes the park and is in Commutes."""

    stores = (InMemoryWikiRepository(), InMemoryRunMemory())
    accepted(
        stores,
        claim(SUBJECT, value={"route": "Neptune Ave"}),
        claim(SUBJECT, "passes", {"side": "north"}, PARK.id),
        claim(SUBJECT, topic_scope(COMMUTES.id), True, COMMUTES.id),
        subjects=(ROUTE, PARK, COMMUTES),
    )

    return render_summary(page_of(stores[0], SUBJECT, reader=EVERYTHING, at=NOW))


def unreleased() -> str:
    """Return the changelog's unreleased entry, its lines joined."""

    entry = CHANGELOG.read_text(encoding="utf-8").split("\n## Unreleased\n", 1)[1]

    return re.sub(r"\s+", " ", entry.split("\n## ", 1)[0])


def test_the_decision_is_accepted_indexed_and_amends_0165() -> None:
    assert "\n- Status: Accepted\n" in ADR.read_text(encoding="utf-8")
    assert f"({ADR.name})" in (ADRS / "README.md").read_text(encoding="utf-8")
    assert "This amends ADR 0165" in flat(ADR)


def test_the_decision_the_wiki_readme_and_the_command_line_quote_a_summary() -> None:
    said = summary()

    assert said == (
        "The way home from NetCost\n"
        '  {"route": "Neptune Ave"}\n'
        '  passes: {"side": "north"} -> Asser Levy Park\n'
        "Topics: Commutes"
    )
    assert "\n".join(f"  {line}" for line in said.splitlines()) in ADR.read_text(encoding="utf-8")
    assert f"```text\n{said}\n```" in WIKI.read_text(encoding="utf-8")
    assert f"```text\n{said}\n```" in CLI.read_text(encoding="utf-8")


def test_the_decision_names_how_topics_are_claimed_and_walked() -> None:
    decision = flat(ADR)

    assert f"`{TOPIC_SCOPE_PREFIX}<id>`" in decision
    assert "`links_to`" in decision
    assert f"1 to {MAX_TOPIC_DEPTH} levels" in decision
    assert "`wiki_claims_by_link`" in decision


def test_the_decision_names_what_a_remote_asks_for_restricted_evidence() -> None:
    decision = flat(ADR)

    for condition in (RESTRICTED_PAGE, RESTRICTED_TOPIC):
        assert f"`{condition.action.value}`" in decision
        assert condition.when in decision, condition.when


def test_the_wiki_readme_names_what_works_a_page_out() -> None:
    readme = flat(WIKI)

    for named in (page_of, render_summary, reached_topics, reached_members):
        assert f"`{named.__name__}`" in readme, named.__name__

    assert "`links_to`" in readme
    assert f"`{TOPIC_SCOPE_PREFIX}<id>`" in readme
    assert "`wiki_page`" in readme
    assert f"(../../../docs/adrs/{ADR.name})" in readme


def test_the_changelog_says_what_pages_do() -> None:
    entry = unreleased()

    assert f"[ADR 0167]({ADR_URL})" in entry
    assert "`wiki_page`" in entry
    assert "`azathoth wiki page`" in entry
    assert "`wiki topic`" in entry
