"""Embedding texts from the command line (ADR 0151).

`model embed` asks one embedding model for a vector per text, and prints
their dimension, the tokens read and the cost, or, with `--output json`,
the vectors themselves. Given `--remote`, it asks that remote, which embeds
with its own providers (ADR 0140).
"""

import sys
from collections.abc import Sequence

from azathoth import api
from azathoth.cli.bootstrap import load_runtime
from azathoth.cli.configuration import CliRuntimeConfiguration
from azathoth.cli.persistence import repositories
from azathoth.cli.remote_choice import chosen_remote
from azathoth.cli.service import catalog_directories, service_instance


def embed_texts(
    identifier: str,
    texts: Sequence[str],
    *,
    dimensions: int | None,
    output: str,
) -> int:
    """Embed texts with one embedding model, and print a summary or the vectors."""

    configuration = CliRuntimeConfiguration.from_environment()

    try:
        instance = (
            service_instance(configuration)
            if chosen_remote() is not None
            else _local_instance(configuration)
        )
        embedded = instance.models.embed(identifier, texts, dimensions=dimensions)
    except api.ApiError as exc:
        print(str(exc), file=sys.stderr)

        return 1

    if output == "json":
        print(embedded.model_dump_json())

        return 0

    print(render_embeddings(embedded, texts=len(texts)))

    return 0


def _local_instance(
    configuration: CliRuntimeConfiguration,
) -> api.Instance:
    """Return the service API over this machine's database, running its providers' models."""

    runtime = load_runtime(configuration)

    return api.Azathoth(
        repositories(configuration),
        directories=catalog_directories(runtime.models),
        language_models=runtime.language_models,
    )


def render_embeddings(
    embedded: api.Embeddings,
    *,
    texts: int,
) -> str:
    """Return what `model embed` prints of an embedding: the model, the shape, the cost."""

    cost = (
        "unknown"
        if embedded.cost_usd is None
        else f"${embedded.cost_usd:.8f} ({embedded.cost_basis})"
    )

    return "\n".join(
        (
            f"Model: {embedded.model}",
            f"Texts: {texts}",
            f"Dimensions: {embedded.dimensions}",
            f"Prompt Tokens: {embedded.prompt_tokens}",
            f"Cost: {cost}",
        )
    )


__all__ = ["embed_texts", "render_embeddings"]
