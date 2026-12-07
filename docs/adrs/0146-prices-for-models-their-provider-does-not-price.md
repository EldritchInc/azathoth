# ADR 0146: Prices for Models Their Provider Does Not Price

- Status: Accepted; amended by ADR 0162
- Date: 2026-11-30

## Context

Azathoth 1.7 reaches providers directly: Anthropic, OpenAI, Google,
xAI, Mistral and NanoGPT. Some say in their model listing what each model
costs. Anthropic's, OpenAI's and Mistral's listings name no price.

An unpriced model can run, but its cost is unknown, never free: scoring a
run that used it fails naming the model, the optimizer never substitutes it
as a cheaper model, and its spend is counted as unpriced. A provider
reached directly would be all but useless to the optimizer.

Bedrock had the same gap, and its operator prices its models in a document
of its own (ADR 0103). Local servers and Ollama are priced in the local
models document (ADR 0145). Neither covers a provider reached directly.

## Decision

### A document prices models by their identifier

`AZATHOTH_MODEL_PRICES` names a JSON document, version 1, whose `models`
map a model's full identifier, `<provider>/<model>`, to its price per
million tokens, with the cached rate when there is one:

```json
{
  "version": 1,
  "models": {
    "anthropic/claude-opus-5-5": {
      "input_usd_per_million_tokens": 5,
      "output_usd_per_million_tokens": 25,
      "cached_input_usd_per_million_tokens": 0.5
    }
  }
}
```

A document that cannot be read, is not JSON, names a model twice, names a
model without its provider, or has a price below zero raises
`ModelPricesConfigurationError`, a `ProviderSetupError` (ADR 0143), so the
command line and the service API stop on it as on any other.

### A declared price fills in; it never overrides

`provider_directories` gives each provider that is on its directory, as
both the command line and the service API reach them (ADR 0143). With a
prices document named, each directory fills in the document's price for a
model its provider lists without one. A model its provider prices keeps
the provider's price, whatever the document says: the provider's own price
is the truth about what it charges. The document is read only when some
provider is on, and each time models are discovered, so a change to it is
seen by the next command.

The variable is kept with the settings as every provider's added since
OpenRouter and Bedrock is (ADR 0144).

### Tokens written to a cache have a rate of their own

This amends ADR 0144, which priced tokens read from a provider's prompt
cache and left the tokens it writes there at the full input rate. Some
providers charge more to write a cache than to read a prompt plainly:
Anthropic does, and the AI Gateway's catalog gives that rate as
`input_cache_write`.

- A price may carry `cache_write_input_usd_per_million_tokens`, in a
  provider's catalog, the Gateway's, or any document that prices models.
- A reply's `cache_write_prompt_tokens` counts the prompt tokens the
  provider wrote to its cache. `prompt_tokens` includes them, as it
  includes the tokens read from the cache; together they are never more
  than the prompt's tokens.
- An estimated cost charges tokens written at the write rate, or at the
  full input rate when the price has none.
- A price or a reply without them serializes as before, so no model's
  fingerprint changes and no recorded reply reads differently.

## Consequences

- A team can price Anthropic's, OpenAI's and Mistral's models once, and
  the optimizer and spend treat them as any priced model.
- What a model costs there is the team's statement. A price that falls out
  of date estimates spend wrongly until it is changed; a reply whose cost
  the provider reports is still billed at that.
- A price the document gives for a model its provider already prices has
  no effect. A negotiated discount is not recorded this way.
- Bedrock's pricing document and the local models document stay as they
  are, each for what it covers.

## Alternatives Considered

### A declared price overrides the provider's

A team could record a negotiated discount. The catalog price would then
disagree with what the provider reports, and a document nobody remembers
writing would silently decide what the optimizer believes.

### Prices built into Azathoth

Azathoth could ship a table of every provider's prices. It would be out of
date by the next price change, and wrong in a way nobody chose. A team's
own document is wrong only where the team let it be.

### One document for every provider, Bedrock and local models included

One file would be simpler to find. Bedrock's document also adds modalities,
and the local models document declares servers; folding them in would
change two documents teams already use, for a provider that needs only
prices.
