# ADR 0158: Stable Sets, Child Grants and Refusal Messages

- Status: Accepted
- Date: 2026-12-05

## Context

The first users of Azathoth 1.7.0 found four faults.

A model's fingerprint changed from one process to the next. Its modalities,
capabilities and efforts are sets, and Python orders a set of strings by
their hashes, which every process seeds anew. A set written as it iterates
read differently in every process, and so did the fingerprint made from it.
Azathoth rediscovers models on every command, so a model observed unchanged
was recorded again by every command: one user's database held 2.78 million
observations. A step's needs hold sets too, so a step that named two or more
efforts, modalities or capabilities had a different definition digest in
every process, and a replay window of scope `step` split by process.

`run_workflow`, `loop_workflow` and `map_workflow` run a child in a process
of its own and pass it only the variables they grant (ADR 0099). They
granted OpenRouter's and Bedrock's, and none of the providers 1.7 added, so
a child workflow reached only OpenRouter and Bedrock.

OpenAI serves some families only through its Responses API. Azathoth
reaches OpenAI through chat completions, which answers a request naming one
of them with a 404, yet discovery listed them (ADR 0148), so the optimizer
could choose a model that never runs.

A refused model request said only its status. "Failed with status 404" did
not say that the model is served only through the Responses API, though
OpenAI's reply did.

## Decision

- **Every set a model holds is written to JSON sorted.** `SortedFrozenSet`
  is a frozenset in Python and a sorted list in JSON. Every set of a model's,
  a step's needs and a local model's is one, and a test fails any model of
  Azathoth's that holds a set any other way.
- **`init` removes the observations 1.7.0 repeated.** It reads each model's
  observations in order, recomputes their fingerprints, keeps the first of
  each run of identical ones, and says how many it removed. An observation
  that recorded a change is never removed. The schema is unchanged.
- **A child reaches every provider its parent does.** The composition tools
  grant every provider's variables, `AZATHOTH_LOCAL_*` and
  `AZATHOTH_MODEL_PRICES`, as implementations 1.0.6, 1.1.6 and 1.0.1, and
  change nothing else. A test ties their grants to every provider Azathoth
  reaches. A local server's key reaches a child when its variable's name
  starts with `AZATHOTH_LOCAL_`, since a grant cannot name a variable the
  local models document names.
- **OpenAI's Responses-only models are not listed.** Discovery leaves out
  the families OpenAI's API reference names `ResponsesOnlyModel`: names that
  hold the word `pro`, `codex`, `cyber`, `daybreak`, `rosalind`,
  `healthcare` or `law`, and the deep research and computer use models.
- **A refused request says what the provider said.** Every refused model,
  embedding and decision request adds the provider's message, from wherever
  its API puts it, on one line and cut to 300 characters. A message that
  repeats 32 characters in a row of anything the request sent is withheld,
  so a prompt never reaches an error, a run's evidence or a log through it.

## Consequences

- An unchanged model is recorded once, however many processes observe it,
  and a step's definition digest is the same in every process.
- A step whose needs name two or more efforts, modalities or capabilities
  gets a new definition digest once, on upgrading: its replay window of
  scope `step` starts afresh, and a remote may show it as changed until it
  is pushed.
- Removing rows frees space inside an SQLite file without shrinking it. The
  changelog says how to give the space back.
- A child workflow reaches every provider its parent does, at the price its
  parent's document gives. A local server keyed by a variable named
  otherwise is reached by its parent only, until children run in their
  parent's process.
- A family OpenAI makes Responses-only later is listed until Azathoth learns
  its name; the guide says to deauthorize it meanwhile.
- A person reads why a provider refused a request without leaving the error.

## Alternatives Considered

### Sort sets only where a fingerprint or digest is made

Every place that hashes a model would have had to remember to, and the next
one would not. Sorting where a set is written covers them all, and the test
covers the next set.

### Remove the repeats in a schema upgrade

A new table would have recorded that the removal ran. `init` is run after
every upgrade already, and finds nothing to remove the second time, so the
schema stays at version 10.

### Grant children everything Azathoth's own process has

A child would have received every secret of its parent's, whatever it
needed. Naming each provider's variables keeps ADR 0099's rule that a tool
receives only what it grants.

### Repeat the provider's message as it is

A provider may quote what it was sent, and a prompt may hold restricted
data. Withholding a message that quotes the request keeps a prompt out of
errors at the cost of the rare message that needed its quote.
