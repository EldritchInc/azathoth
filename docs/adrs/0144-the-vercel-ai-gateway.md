# ADR 0144: The Vercel AI Gateway

- Status: Accepted; amended by ADR 0146, ADR 0150
- Date: 2026-11-30

## Context

Azathoth 1.7 widens the models a workflow can use. The Vercel AI Gateway
serves many providers' models behind one key. Its catalog, `GET /v1/models`,
lists each model with its type, modalities, limits and price per token,
including what a prompt token costs when the provider reads it from its
own prompt cache. Its completions are OpenAI-shaped. It is also the route
to decision models such as TypeSafe AI's Jev, which answer typed questions
at `POST /v1/decisions` rather than completing prompts.

Providers plug in through one seam (ADR 0143). Until now, each provider's
settings had fields of their own.

## Decision

### The Gateway is a provider

`AIGatewayIntegration` turns the Gateway on when `AI_GATEWAY_API_KEY`
holds a key, and comes after OpenRouter and Bedrock in
`provider_integrations()`. Its models are named
`ai-gateway/<creator>/<model>`. The same model reached through OpenRouter,
or directly, is a different entry in the catalog, because each route has
its own price, limits and terms, and a portfolio approves a route, not
only a model.

### The catalog is read as the Gateway gives it

- Only models of type `language` are listed. Embedding and decision
  models wait for the steps that use them.
- Input and output modalities keep the ones Azathoth knows; a `pdf` input
  is a `file`, and a model that takes one is sent PDFs.
- The tags `tool-use` and `vision`, an image input, and the
  `structured_outputs` parameter become capabilities.
- A price per token becomes a price per million. A model priced in tiers
  by context size takes its base price; a missing or negative price
  leaves the model unpriced; a non-positive limit is unknown.

### Cached prompt tokens are priced at their own rate

A model's price may carry a cached input rate, as the Gateway's
`input_cache_read` gives one, and a reply says how many of its prompt
tokens the provider read from its cache, as OpenAI-shaped replies say in
`prompt_tokens_details.cached_tokens`. A cost Azathoth estimates charges
those tokens at the cached rate, or at the full input rate when the price
has none. A price or a reply without them serializes as before, so no
model's fingerprint changes and no recorded reply reads differently.

### A cost is the Gateway's when it says, and estimated otherwise

Gateway models run through the shared OpenAI-shaped client. A reply that
reports what it cost is billed at that; one that does not is estimated
from the catalog price, cached tokens included.

### Every other provider's variables are kept as secrets

`ProviderSettings` and `CliRuntimeConfiguration` gain `provider_secrets`:
the set variables of every provider without fields of its own, the
Gateway's key first among them, each a secret that is never printed.
OpenRouter's key and Bedrock's variables keep their fields, so no caller
changes.

## Consequences

- One key reaches every model the Gateway serves, discovered and priced
  as OpenRouter's are, and approved into a portfolio the same way.
- The Gateway's tiered prices are not applied; a prompt past a tier's
  boundary costs more than Azathoth estimates. A reply's own cost, when
  the Gateway reports one, is what spend records.
- Cache writes are not priced apart, since an OpenAI-shaped reply does not
  count them; a provider that charges more to write its cache costs a
  little more than estimated on the first call.
- Decision models, Jev among them, are in the catalog and not yet listed,
  until the decision step reaches them.

## Alternatives Considered

### Naming Gateway models by their creator, as `anthropic/<model>`

The model would read as the same everywhere, but a portfolio could not
tell a Gateway route from a direct one, and a provider added later under
the creator's own name would collide with it.

### Applying tiered prices

A cost could be estimated by the tier a prompt's size falls in. It would
need each prompt's size before the call and a rule for every shape of
tier; the base price is right for most calls, and wrong only above the
first tier.

### Keeping the Gateway's key in a field of its own

A field per provider would be plainest for one provider, and would grow a
field for every provider 1.7 adds. One field of secrets keeps the settings
the same size however many providers there are.
