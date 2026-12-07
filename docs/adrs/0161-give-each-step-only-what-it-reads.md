# ADR 0161: Give Each Step Only What It Reads

- Status: Accepted
- Date: 2026-12-07

## Context

Each step of a layer was given the run's context as the layer began, then
the inputs bound for it (ADR 0017, ADR 0019). That context holds every
event every earlier step produced, so each step was given everything that
came before it, and its evidence recorded all of it as what went in.

A step reads in only two ways. It reads values from named steps and
constants through its bound inputs, and it reads the run's context by an
event's name: a prompt or a decision template's event-field bindings, and
`EventFieldStrategy`, read the latest event of a type. Every shipped
workflow reads one event by name, the run's input, and everything else
from named steps and constants. The engine reads the run's input,
resolved content, sensitivity and lineage for itself, and those are only
ever in the run's initial context.

A step that was given everything could read anything, so nothing showed
what a step depended on, and one step's events reached every step after
it whether or not it needed them.

## Decision

- **A strategy declares what it reads from the run's context by name.**
  `ReadsContext` is the protocol, and `context_reads` names the event
  types: a template the types its event-field bindings name, an
  `EventFieldStrategy` its one type, and a tool or a fixed prompt none. A
  replayed strategy reads what the strategy it stands in for reads. A
  strategy that declares nothing reads nothing by name.
  `context_reads(strategy)` returns a strategy's declaration.
- **A step is given only what it reads.** It is given the run's initial
  context, then the latest event of each type its strategy declares, in the
  order the run recorded them, then the inputs bound for it. It is given
  no other event a step produced.
- **Inputs are resolved as before.** An input bound to a named step, a
  constant or an event of the run's context is resolved from the run's
  context as the layer began, and bound after what the step is given.
- **A strategy that reads what it did not declare does not find it.**
  Reading the latest event of an undeclared type fails as any missing
  event does: "No context event found with type 'note.written'."
- **The run's context is unchanged.** Each layer's steps still commit
  their events to the run's context in declared order, so the run's final
  context is its start and every step's events, as before.

This amends ADR 0017, whose steps were each given the layer's starting
context, and ADR 0019, whose inputs were bound onto it.

## Consequences

- A step's evidence records what went into it and what came out, and
  nothing else. Every prompt the shipped workflows send is unchanged.
- What a step depends on is in its document: its inputs, and the event
  types its templates name.
- One step's events reach a later step only when the later step names
  them, the rule 1.8's memory keeps between agents and people.
- A strategy of someone's own that read the run's context without
  declaring it no longer finds what it read, and fails. It declares
  `context_reads` to read it again.
- A step's stored context is the run's initial context and a few events
  more, so it is mostly a prefix of the run's log (ADR 0160).

## Alternatives Considered

### Give a strategy that declares nothing the whole context

Every strategy of someone's own would keep working unchanged. But a
strategy that declares nothing would still be given every step's events,
and what it depends on would show nowhere. A strategy that reads the run's
context says so.

### Give each step only its bound inputs

A step would read the run's context only through inputs bound to its
events. Every template's event-field binding, including every shipped
workflow's binding of the run's input, would have to become a step input.
Templates already name what they read.

### Give every event of a type a step reads

A template and an `EventFieldStrategy` read the latest event of a type,
so the earlier ones would only be carried, not read.
