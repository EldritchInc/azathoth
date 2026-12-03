# ADR 0157: Pricing xAI's Models From Its Listing

- Status: Accepted
- Date: 2026-12-02

## Context

Azathoth reaches xAI directly through its OpenAI-shaped listing, `GET
/v1/models`, which names each model and nothing else (ADR 0148). Every
`xai/<id>` model is a text model with no price until a prices document
prices it (ADR 0146). Until then the optimizer never substitutes it, its
spend is unknown, and every team copies xAI's pricing page by hand and
keeps it current.

xAI's own listing, `GET /v1/language-models`, gives each model's input and
output modalities, its aliases, and its prompt, cached prompt, image prompt,
completion and search prices as integers. ADR 0148 left it unread because
its units were not confirmed. xAI's API reference prices grok-2 at `20000`
a prompt token and `100000` a completion token, and xAI's published price
for grok-2 was $2 and $10 per million tokens. So a price is in
ten-thousandths of a dollar per million tokens.

## Decision

- **xAI's models are read from `GET /v1/language-models`.** A model whose
  output modalities include text is listed as `xai/<id>`. Those that answer
  only in images or video are left out by what the listing says, not by
  their names. A model is named by its ID, never by one of its aliases.
- **A model reads images when the listing says so.** A model whose input
  modalities include `image` takes image input and has vision. Its limits
  stay unknown, so a step that requires files or a minimum context window
  is never filled by it.
- **A model is priced as xAI prices it.** Its prompt, cached prompt and
  completion prices are divided by 10,000 to give dollars per million
  tokens. The image prompt and search prices are not read: Azathoth never
  asks xAI to search, and a prompt's image tokens are priced at its text
  rate.
- **A price of nothing is no price.** A model with no prompt or completion
  price, or a price of zero, is unpriced. A cached price of zero is no cached
  price, and cached tokens are charged in full.
- **The prices document still fills in.** It prices an `xai/<id>` model the
  listing leaves unpriced, and never overrides xAI's own price (ADR 0146).

## Consequences

- An authorized xAI model can be substituted by the optimizer, and what it
  spends is known, with no document to write or keep current.
- A step that requires images can be filled by an xAI model that reads
  them.
- xAI bills a whole request at its long-context rates, about twice the
  others, once its prompt reaches 200,000 tokens. The listing gives one
  price, and a model's price has one rate, so Azathoth estimates such a
  request at the lower one. The xAI guide says so.
- A price xAI changes is picked up the next time its models are listed, as
  any provider's is.
- The units rest on xAI's documentation. Azathoth's tests use a stand-in
  built from it, and the first real listing is checked against xAI's
  pricing page before 1.7.0 is released.

## Alternatives Considered

### Keep pricing xAI's models in the prices document

Every team would copy xAI's prices by hand, and a price xAI lowers would
stay high in every document that copied it.

### Treat a price of zero as free

The optimizer prefers a free model wherever it can. A model xAI lists at
zero because it gives no price would be chosen for every step it can fill.
An unpriced model is never chosen, which is the safer mistake.

### Price long prompts at xAI's long-context rates

The listing gives no long-context rate, and a model's price has one rate
for each kind of token. Prices with tiers can come when the listing gives
them, or when a second provider needs them.

### Keep listing every model by its name

The name rule had to learn each new family that draws or films. The listing
says what each model answers in.
