# ADR 0150: Decision Steps

- Status: Accepted
- Date: 2026-12-01

## Context

A decision model answers typed questions about one input instead of
completing a prompt. The AI Gateway serves them at `POST /v1/decisions`, in
the shape of OpenAI's Decisions API, with any decision model answering.
TypeSafe AI's Jev is one: text only, a 32K context, $0.04 per million input
tokens and nothing for output.

A question is one of three types:

- a `predicate`, answered with the probability that it holds;
- a `choice` among 1 to 255 values, strings or booleans, answered with the
  value chosen, the model's confidence and each value's probability;
- a `score` on an ordered scale of 2 to 10 levels, answered with the
  probability-weighted average of the level indexes from 0, the model's
  confidence and each level's probability.

A model may refuse a question and answer the others; the input is billed
either way. Each question has a name, unique within a request, and answers
come back in question order.

Classifying, routing and grading are what workflows already ask prompt
steps to do, with a parse of the reply and no probabilities. The Gateway
listed decision models in its catalog, and Azathoth left them out until a
step could use them (ADR 0144).

## Decision

### Decision models are a kind of model

A decision model's output modality is `decision`. A model query that does
not ask for decisions never finds a decision model, and one that does finds
nothing else, so a prompt step is never given one, and a decision step is
never given a language model, whatever their other requirements say.

The AI Gateway lists the catalog's models of type `decision` beside its
language models, as `ai-gateway/<creator>/<model>`, taking text and giving
decisions, with their context window. A decision model priced for its input
alone costs nothing for its output; a language model priced so is still
unpriced.

A registry holds decision models beside language models. An identifier
names one model of one kind.

### Questions and answers

`DecisionRequest` asks at least one question of one input, its text and,
optionally, a JSON object beside it. Questions are validated to the API's
limits before anything is sent: types, names unique within the request,
choices and levels within their counts, no value or label offered twice,
and no string and boolean of the same text in one choice.

`DecisionResponse` holds the answers, in question order, with the tokens,
the latency and the cost, billed or estimated as any model call's (ADR
0132). Its answers become one JSON object keyed by question name:

| Answer | Fields |
| --- | --- |
| Predicate | `refused`, `probability` |
| Choice | `refused`, `choice`, `confidence`, `probabilities` by value |
| Score | `refused`, `score`, `confidence`, `probabilities` by level label |
| Refusal | `refused: true`, and its question type's other fields null, with no probabilities |

A boolean choice is keyed `true` or `false`. A confidence the model did not
give is null.

### A refusal is an answer

A refused question is answered `refused: true`, its question type's other
fields null, and the step succeeds. The model's refusal is what it decided
about that question: an output bound to it is null rather than missing, a
condition can route on it, and the other answers are kept. A step whose
confidence is an answer's probability or confidence fails on a refusal, as
any step fails whose confidence is not a number.

### The step

A decision step is a prompt-backed step whose model selection asks for a
decision model: its input is a prompt template, bound as a prompt step's
is, and it declares its questions. It is chosen, optimized, benchmarked and
promoted as a prompt step is, among decision models only. Its output is the
answers object, so outputs bind by path, such as `["queue", "choice"]`, and
an answer's probability or confidence can be the step's confidence (ADR
0098).

### Data

Jev's data retention is unknown, so it gets no no-retention declaration.
Restricted inputs reach it only as they reach any model without one.

### Where decisions come from

Decision models are reached through the AI Gateway in 1.7. A decision is a
step, not a tool: a tool would hide its model from the portfolio, the
optimizer and the evidence.

## Consequences

### Positive

- Workflows classify, route and grade with probabilities, not parsed text,
  and branch on how sure the model was.
- Decision models are chosen and optimized as any model is, and their cost
  is counted.
- A prompt step can never be given a model that cannot complete prompts.

### Negative

- A query that does not ask for decisions no longer finds decision models,
  so a listing of every model matching empty requirements leaves them out.
- The Gateway's catalog type `decision` and its input-only pricing are read
  as its documentation describes them; a stand-in answers as documented.

## Alternatives Considered

### A capability, not a modality

Rejected. A capability is something more a model can do; a decision model
cannot do the one thing every prompt step asks, so a step that did not
require the capability would be given one.

### A decision tool

Rejected. A tool's model would be invisible to the portfolio, to the
optimizer and to the evidence, and its cost would not be counted.

### Fail the step on a refusal

Rejected. A refusal is an answer about one question, and failing would throw
away the others, then pay to ask them all again.
