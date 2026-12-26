# ADR 0174: Run Workflows for Agents

- Status: Accepted; amended by ADR 0175
- Date: 2026-12-24

## Context

The mutable context keeps a slice for each agent, `agent:` and its ID
(ADR 0172), but nothing made an agent, nothing ran for one, and nothing
could stop what ran. 1.8's agents are workflows that keep working: a
looping job reads what it last decided, acts, and writes what it decided
next. Each needs a name an operator can find it by, a slice of memory no
other agent writes, and a way to be paused, stopped and ended that the
runs acting for it obey.

What an agent does is its workflows' to say. The engine knows no users,
and an agent is not one: it is an ID that runs act for, a status, and every
change ever made to it. Who may make and change agents on a remote is the
remote's policy to decide, as for every other action, and the team tier
maps roles onto it.

A run that acts for no agent must read, write and record exactly what it
did before agents, so no workflow written for 1.7 changes behaviour.

## Decision

- **An agent is kept with every change made to it.** `azathoth.agents`
  keeps each `Agent`, its ID, name, `status` and revision, who created it
  and when, and every `AgentChange`, never changed or removed: `created`,
  `paused`, `resumed`, `stopped` and `ended`, each with who made it, when,
  and the reason given. An agent is created `active`; an active one is
  paused or stopped, a paused one resumed or stopped, a stopped one
  resumed, and any but an ended one ended. An ended agent keeps a
  tombstone, who ended it, when and why, and is never changed again.
  Schema version 11 adds `agents` and `agent_changes`, which
  `Repositories.agents` opens.
- **Ending an agent unsets its slice.** Every value of `agent:` and its ID
  is unset as a write by whoever ended it, so the slice's history stays,
  and the slice is never written again.
- **The service API, the command line and a remote manage agents.**
  `agents.list`, `get`, `history` and `paused_runs` read them, the new
  `read_agents` action, audited as `agent_read`. `agents.create`, `pause`,
  `resume`, `stop` and `end` make and change them, the new
  `manage_agents` action, audited as `agent_created`, `agent_paused`,
  `agent_resumed`, `agent_stopped` and `agent_ended`. `azathoth agent`
  asks them, here or on a remote. `manage_agents` is an action of high
  privilege, since an agent's runs act on their own and ending one
  removes its memory. This amends ADR 0127: six actions are of high
  privilege, not five.
- **A run acts for an agent, and so does its whole tree.** `workflow run`
  and `workflow invoke` take `--agent`, and `runs.run` and `runs.invoke`
  take `agent_id`. The agent must exist and be active, or nothing starts.
  The root run records it as a `workflow.run.agent` event, and lineage
  carries `agent_id` to every child, which acts for its root's agent and
  takes no other. `RunDetail.agent_id` names it, and `run show` prints
  `Agent ID:`. A run that acts for no agent records nothing, and its
  lineage carries none.
- **A step reaches its agent's slice by asking for it.** `context_get`,
  `context_set` and a declared `context` read take `slice`, `instance`
  unless `agent` is given. Given `agent`, production reads and writes
  `agent:` and its ID; a tree not started for production writes its own
  slice of it, `run:`, its root run's ID, `/agent:` and the agent's ID,
  and reads the agent's values with those over them. A run that acts for
  no agent has no agent's slice. A read of the instance's slice names no
  slice, so every step kept before keeps its digests. This amends ADR
  0172: a tree's slice of an agent's is a slice too, read by operators
  and never written by them.
- **A run checks its agent before each layer.** Through the agents its
  `MemoryAccess` reaches, a run of an active agent carries on. A paused
  agent stops a root run there with `RunAgentPausedError`, recorded in its
  journal as `run.paused` and unfinished; a child carries on, and its root
  stops before its own next layer. A stopped or ended agent, or one that
  cannot be found, halts a run of any depth there as a failed step halts
  it: the layer's first step fails with `RunAgentStoppedError` or
  `RunAgentEndedError`, the rest of the layer is skipped, and the run's
  `RunError` is `agent_stopped` or `agent_ended`.
- **Paused runs resume once their agent is no longer paused.** The journal
  names the runs paused for an agent until each is resumed, and
  `agents.paused_runs` returns them with the command that resumes each.
  `azathoth agent resume`, `stop` and `end` resume every one, as `run
  resume` or `invocation resume` would: a run of an active agent carries
  on where it stopped, and one of a stopped or ended agent halts.

## Consequences

- A run that acts for no agent reads, writes and records what it did
  before: its lineage, its step digests, the context tools' slices and the
  service API's views of it are the ones the contract tests pinned before
  agents were added.
- An agent's memory is its own. No other agent's runs reach its slice, a
  trial of its workflow changes nothing it reads in production, and ending
  it leaves its history readable.
- Pausing an agent is safe to undo: what was running stops at a step's
  edge, keeps its journal, and continues from there. A child already
  running finishes its work first, so a step that started a long child
  holds its root until that child is done.
- Stopping an agent ends its runs' work at once, and a stopped agent can
  be resumed, starting new runs only. Ending one is for ever.
- `agents.resume`, `stop` and `end` in the service API change the agent
  alone. A caller of the API resumes its paused runs itself, so a call
  that changes an agent never waits on a workflow.
- Finding paused runs reads the journal's last entry of each run whose
  last entry is `run.paused`. An index of paused runs, should there be
  many, is a later decision.
- The launch workflow and the looping job that keep an agent working, a
  cap on what each agent spends, and reading another agent's slice by
  permission come in a later release.

## Alternatives Considered

### Make agents users

An agent signing in as a principal of its own would let a remote's policy
decide what it may do. But the engine knows no users, and who acts on a
remote is a caller the remote's tokens name. An agent is what runs act
for, not who calls.

### Pause every run in the tree

A child pausing itself before its own next layer would stop sooner. But a
child's run is a step of its parent, and a child that stopped unfinished
would fail that step, which its failure policy might retry or tolerate.
Only a root's stop leaves its tree resumable as it was.

### Record why a run halted on the run itself

A `WorkflowRun` naming the agent that halted it, rather than a failed step,
would say so plainly. But every reader of a halted run, the service API,
the command line, telemetry and resuming, expects a halted run to name the
failed step that halted it. A step failed with `RunAgentStoppedError` says
the same, and the run's `RunError` names `agent_stopped`.

### Resume paused runs inside the service API

`agents.resume` resuming its paused runs itself would leave a caller of the
API less to do. But it would run whole workflows inside a call that changes
an agent, on a remote too, with no events to report them. The command line
resumes them one by one, reporting each as `run resume` does.

### Keep a trial tree's agent writes in its run slice

A tree not started for production writing its agent's values to `run:` and
its root run's ID would need no new slice. But one tree may write both the
instance's values and its agent's under one key, and a read of either must
show only its own.
