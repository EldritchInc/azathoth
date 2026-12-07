"""Shared execution behavior for language-model-backed strategies."""

import json

from pydantic import JsonValue

from azathoth.prompting.content import read_prompt_content
from azathoth.prompting.exceptions import PromptOutputFormatError
from azathoth.prompting.models import ModelBinding
from azathoth.prompting.output_format import PromptOutputFormat, parse_json_reply
from azathoth.prompting.replay import prompt_replay_key
from azathoth.providers import (
    LanguageModel,
    ModelResponse,
    Prompt,
    giving_prompt_content,
    split_effort,
)
from azathoth.strategies import (
    StrategyExecutionMetrics,
    StrategyOutcome,
    StrategyResourceBinding,
)


async def execute_prompt(
    *,
    prompt: Prompt,
    language_model: LanguageModel,
    model_binding: ModelBinding | None,
    output_format: PromptOutputFormat = PromptOutputFormat.TEXT,
    strategy_name: str | None = None,
) -> StrategyOutcome:
    """Execute a prompt and translate its response into a strategy outcome.

    See `execute_prompt_response`, which also returns the response.
    """

    outcome, _ = await execute_prompt_response(
        prompt=prompt,
        language_model=language_model,
        model_binding=model_binding,
        output_format=output_format,
        strategy_name=strategy_name,
    )

    return outcome


async def execute_prompt_response(
    *,
    prompt: Prompt,
    language_model: LanguageModel,
    model_binding: ModelBinding | None,
    output_format: PromptOutputFormat = PromptOutputFormat.TEXT,
    strategy_name: str | None = None,
) -> tuple[StrategyOutcome, ModelResponse]:
    """Execute a prompt; return its strategy outcome and the model's response.

    The response carries what the outcome does not, such as the provider's
    own citations (ADR 0116).

    With JSON output, the reply is parsed into the outcome's output. The
    content a prompt shows is checked and read before the model is called,
    and given to its provider for the length of the call (ADR 0115).

    Raises:
        PromptContentError: The prompt shows content this run cannot give.
        ModelBindingMismatchError: The response came from another model.
        PromptOutputFormatError: The reply is not valid JSON when JSON output
            is declared.
    """

    contents = await read_prompt_content(prompt, strategy_name=strategy_name)

    with giving_prompt_content(contents):
        response = await language_model.complete(prompt)

    if model_binding is not None:
        model_binding.validate_response(response)

    output: JsonValue = response.text

    if output_format is PromptOutputFormat.JSON:
        try:
            output = parse_json_reply(response.text)
        except json.JSONDecodeError as exc:
            if strategy_name is None:
                message = f"Prompt reply is not valid JSON: {exc.msg}."
            else:
                message = f"Prompt strategy {strategy_name!r} replied with invalid JSON: {exc.msg}."

            raise PromptOutputFormatError(message) from exc

    outcome = StrategyOutcome(
        output=output,
        resources=(
            (
                StrategyResourceBinding(
                    kind="model",
                    identifier=model_binding.identifier,
                ),
            )
            if model_binding is not None
            else ()
        ),
        metrics=StrategyExecutionMetrics(
            provider=response.provider,
            model=response.model,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            total_tokens=response.total_tokens,
            cached_prompt_tokens=response.cached_prompt_tokens or None,
            cache_write_prompt_tokens=response.cache_write_prompt_tokens or None,
            latency_ms=response.latency_ms,
            estimated_cost_usd=response.estimated_cost_usd,
            cost_basis=response.cost_basis,
            effort=None if model_binding is None else split_effort(model_binding.identifier)[1],
            replay_key=(
                None
                if model_binding is None
                else prompt_replay_key(
                    model=model_binding.identifier,
                    prompt=prompt,
                    output_format=output_format,
                )
            ),
        ),
    )

    return outcome, response
