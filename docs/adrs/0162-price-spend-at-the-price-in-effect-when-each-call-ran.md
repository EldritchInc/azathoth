# ADR 0162: Price Spend at the Price in Effect When Each Call Ran

- Status: Accepted
- Date: 2026-12-07

## Context

A model call's cost was fixed when it ran (ADR 0132). A provider that
reports what it charged gives a billed cost; otherwise Azathoth estimated
it from the model's price at that moment, the provider's own or the prices
document's (ADR 0146). Spend added up those recorded costs.

So spend was only as right as the price was the moment each call ran. A
call made before its model was priced stayed unpriced, even once a price
was given. A price set wrongly, then corrected, stayed wrong for every call
made before the correction. And the prices document held one price per
model, so it could not say what a model cost before its price changed.

A call's recorded tokens could price it again, but a step recorded only its
prompt and completion tokens, not the cached and cache-written ones a price
rates apart, and a decision step not the effort its model was asked for.
Budgets, next, must trust what a call cost.

## Decision

- **Every call records each kind of token a price reads.** A step's
  metrics and a judge call's usage record the prompt tokens its provider
  read from its prompt cache and wrote there, when the reply named any. A
  decision step records the effort its model was asked for. A count the
  reply did not name is left out, so what was recorded before 1.8 reads and
  serializes as it always did.
- **The prices document dates its prices.** Version 2 gives each model a
  list of prices, each in effect `from` a date or a time `until` another. A
  date is its midnight in UTC and a time says its offset; a price with no
  `until` runs until the next one's `from`, and only a model's first price
  may name no `from`. Prices that overlap, come out of order or end before
  they begin are refused, naming the model and the dates. A version 1 price
  is in effect at every time. Discovery fills in the price in effect when it
  lists a model.
- **A model's price at a time is its provider's, else the document's.** It
  is the provider's own as Azathoth last observed it by then, from the
  provider model observations it keeps; else the document's price in effect
  then; else unknown. A provider's own price is never overridden. A price
  the document fills into a listing is marked `priced_by: "document"`, so an
  observation of it is never taken for the provider's; an observation made
  before 1.8 counts as the document's when its price is the one the
  document gave then. A variant costs what its model costs.
- **Spend prices each call not billed at the price in effect when it ran.**
  Its recorded tokens are priced again, each kind at its own rate. What it
  recorded is kept beside the price then. A billed cost is what the
  provider charged and is never priced again, and a call whose tokens are
  unknown, or that nothing priced then, keeps only what it recorded.
- **A report says what the calls cost then wherever that differs.** Its
  totals and groups gain `estimated_then_usd` and `unpriced_then_calls`,
  set only where they differ from what the calls recorded. The CSV gains
  two trailing columns, empty where they do not, and the text says "at
  prices then" beside what was recorded. A prices document that cannot be
  used is a provider configuration error.

This amends ADR 0132, whose spend was what each call recorded, and ADR
0146, whose prices document held one price per model.

## Consequences

- Spend can be corrected after the fact: give a model the price it had,
  dated, and every call it made is priced at it. Billed costs never move.
- What every call recorded stays its evidence. A report that nothing
  priced again is exactly what it was.
- A call made before its model was first observed, with no document price
  for then, keeps what it recorded: Azathoth does not guess a provider's
  price backwards.
- A provider's own price that happens to equal the document's when it was
  observed, before 1.8, is read as the document's. At that moment the
  two are the same price.
- A model the document prices gets a new fingerprint once, as it is marked;
  changing its price in the document already did that.
- Budgets can cap what a call will cost at the price in effect now, and
  report what calls cost at the price in effect then.

## Alternatives Considered

### Rewrite each call's recorded cost

Spend would read one figure, corrected. But a call's recorded cost is its
evidence of what Azathoth said then, and a run is never edited after it
ends. Both are kept.

### Keep prices only in the document

One source would be simpler. But a provider's own price is the truth about
what it charges, and the observations Azathoth already keeps say when it
changed.

### Price calls before a model was observed at its first observed price

More calls would be priced. But a provider's price before Azathoth saw it
is not known; the document can say it, dated, when it is.
