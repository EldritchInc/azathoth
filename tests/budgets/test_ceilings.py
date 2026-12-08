"""Tests that what a model call may cost is worked out before it is asked (ADR 0164)."""

import pytest
from pydantic import ValidationError

from azathoth.budgets import (
    ASCII_CHARACTERS_PER_TOKEN,
    SHOWS_CONTENT,
    UNPRICED,
    CallCeiling,
    completion_ceiling,
    cost_at_most,
    decision_ceiling,
    embedding_ceiling,
    tokens_at_most,
)
from azathoth.inputs import ContentRef
from azathoth.providers import (
    ContentPart,
    DecisionRequest,
    EmbeddingRequest,
    ModelPricing,
    PredicateQuestion,
    Prompt,
    TextPart,
)

PRICE = ModelPricing(input_usd_per_million_tokens=3.0, output_usd_per_million_tokens=15.0)

FREE = ModelPricing(input_usd_per_million_tokens=0.0, output_usd_per_million_tokens=0.0)

IMAGE = ContentRef(digest="a" * 64, media_type="image/png", size_bytes=2_048)


# Tokens


def test_ascii_is_taken_to_be_a_token_every_three_characters_rounded_up() -> None:
    assert ASCII_CHARACTERS_PER_TOKEN == 3
    assert [tokens_at_most(text) for text in ("", "a", "abc", "abcd", "x" * 300)] == [
        0,
        1,
        1,
        2,
        100,
    ]


def test_every_other_character_is_taken_to_be_a_whole_token() -> None:
    assert tokens_at_most("東京") == 2
    assert tokens_at_most("café") == 2
    assert tokens_at_most("naïve résumé") == 3 + 3


def test_english_is_taken_to_be_half_again_the_tokens_a_tokenizer_makes_of_it() -> None:
    sentence = "The quick brown fox jumps over the lazy dog. " * 20
    words_and_stops = len(sentence.split()) + sentence.count(".")

    assert tokens_at_most(sentence) >= 1.5 * words_and_stops


# Cost


def test_tokens_cost_their_rates_per_million() -> None:
    assert cost_at_most(1_000_000, 0, PRICE) == 3.0
    assert cost_at_most(0, 1_000_000, PRICE) == 15.0
    assert cost_at_most(3_000, 4_096, PRICE) == pytest.approx(0.009 + 0.06144)


# A completion


def test_a_completions_ceiling_is_its_text_and_the_output_allowance() -> None:
    ceiling = completion_ceiling(Prompt(text="x" * 3_000), PRICE, 4_096)

    assert (ceiling.prompt_tokens, ceiling.output_tokens) == (1_000, 4_096)
    assert ceiling.cost_usd == pytest.approx(cost_at_most(1_000, 4_096, PRICE))
    assert ceiling.unknown_because is None


def test_the_output_allowance_sets_the_output_a_completion_may_cost() -> None:
    small = completion_ceiling(Prompt(text="Hi."), PRICE, 256)
    large = completion_ceiling(Prompt(text="Hi."), PRICE, 8_192)

    assert (small.output_tokens, large.output_tokens) == (256, 8_192)
    assert large.cost_usd is not None and small.cost_usd is not None
    assert large.cost_usd > small.cost_usd


def test_a_free_model_may_cost_nothing() -> None:
    assert completion_ceiling(Prompt(text="Hi."), FREE, 4_096).cost_usd == 0.0


def test_an_unpriced_models_ceiling_is_unknown_and_says_why() -> None:
    ceiling = completion_ceiling(Prompt(text="Hi."), None, 4_096)

    assert (ceiling.prompt_tokens, ceiling.cost_usd, ceiling.unknown_because) == (
        1,
        None,
        UNPRICED,
    )


def test_a_prompt_that_shows_content_has_an_unknown_ceiling_and_says_why() -> None:
    prompt = Prompt(parts=(TextPart(text="What is in this image?"), ContentPart(content=IMAGE)))

    ceiling = completion_ceiling(prompt, PRICE, 4_096)

    assert (ceiling.prompt_tokens, ceiling.cost_usd, ceiling.unknown_because) == (
        None,
        None,
        SHOWS_CONTENT,
    )


# A decision and an embedding


def test_a_decisions_ceiling_is_its_request_as_json_and_the_allowance() -> None:
    request = DecisionRequest(
        text="The screen arrived broken.",
        questions=(PredicateQuestion(name="damaged", instructions="Is it damaged?"),),
    )

    ceiling = decision_ceiling(request, PRICE, 4_096)

    assert ceiling.prompt_tokens == tokens_at_most(request.model_dump_json())
    assert ceiling.prompt_tokens > tokens_at_most(request.text)
    assert ceiling.output_tokens == 4_096


def test_an_embeddings_ceiling_is_every_text_and_no_output() -> None:
    request = EmbeddingRequest(texts=("Earth is round.", "Paris is in France."))

    ceiling = embedding_ceiling(request, PRICE)

    assert (ceiling.prompt_tokens, ceiling.output_tokens) == (5 + 7, 0)
    assert ceiling.cost_usd == pytest.approx(12 * 3.0 / 1_000_000)


def test_an_unpriced_embedding_has_an_unknown_ceiling() -> None:
    assert embedding_ceiling(EmbeddingRequest(texts=("x",)), None).unknown_because == UNPRICED


def test_a_ceiling_says_why_exactly_when_its_cost_is_unknown() -> None:
    with pytest.raises(ValidationError):
        CallCeiling(prompt_tokens=1, output_tokens=1, cost_usd=None)

    with pytest.raises(ValidationError):
        CallCeiling(prompt_tokens=1, output_tokens=1, cost_usd=0.1, unknown_because=UNPRICED)
