# ADR 0175: Keep Agents Working

- Status: Accepted
- Date: 2026-12-26

## Context

ADR 0174 made agents: an ID that runs act for, a slice of the mutable
context of its own, and a status its runs obey. It left four things for
later. Nothing started an agent's work or kept it going, so an operator
ran each of its workflows by hand. What an agent spent was counted with
the instance's, and no cap held one agent back without holding back the
rest. No agent could read what another decided, so agents that work
together had to copy it through the instance's slice. And a paused
agent's children carried on until they finished, so a step that started a
long child held its root until that child was done.

An agent that keeps working is a loop: invoke a workflow, wait, invoke it
again, and stop when the agent is no longer active. The engine knows no
users and runs no scheduler of its own, and complex mechanisms are mostly
workflows, not code. What an agent decides stays its own, and no
information leaks between agents that no operator chose to share.

## Decision

- **A paused agent's children stop as its root does.** A run of any depth
  checks its agent before each layer, and a paused agent stops it there
  with `RunAgentPausedError`, journaled as `run.paused` and unfinished. An
  attempt whose child stopped so, or that failed while the agent is
  paused, records no failure and is not retried: its run stops too, its
  layer uncommitted and the attempt left to execute again under its
  number, so the pause climbs to the root. An invocation whose run stopped
  so stays incomplete, never failed. `agents.paused_runs` names the roots
  alone, each with `paused_children`, how many of its tree stopped with it,
  and resuming a root resumes its tree, each child from its journal under
  its step attempt's key. A command whose run was paused exits with status
  75, distinct from a failure. This amends ADR 0174: a child no longer
  carries on until its root stops.
- **What an agent spends is kept with it.** Each `SpentCall` names the
  agent its step's tree acts for, kept in the new `model_spend.agent_id`
  column. `spend.report` takes `agent_id`, and `azathoth spend --agent
  <AGENT_ID>` reports one agent's spend alone, printing `Agent ID:`.
- **A budget can cap one agent.** A budget per day, week or month may name
  an agent, kept in the new `budgets.agent_id` column, and is counted
  against that agent's calls alone, beside the instance's budgets, which
  still count every call. A budget per run names none.
  A reservation names the agent too, in `spend_reservations.agent_id`.
  `budgets.set` and `budgets.clear` take `agent_id`, and `azathoth budget
  set` and `clear` take `--agent <AGENT_ID>`. A refused call names the
  budget it would cross, such as `per day of agent <ID>`. This amends ADR
  0164: a budget is kept by its scope, its workflow and its agent.
- **An agent names the workflow it loops on.** `Agent` and `AgentChange`
  gain `loop_workflow_id`. A `looped` change names it, or clears it, and
  leaves the agent's status as it was, from `active`, `paused` or
  `stopped`. `agents.create` takes `loop_workflow_id`, `agents.set_loop`
  changes it, audited as `agent_looped`, and `azathoth agent create
  --loop` and `azathoth agent loop` ask them.
- **A launch workflow starts an agent.** `agents.launch` creates an agent
  and invokes a workflow's production state for it, as `runs.invoke`
  invokes it. When the invocation does not succeed, the agent is stopped,
  the reason saying why, so an agent that failed to start never loops. It
  is the `manage_agents` and `invoke` actions together, audited as
  `agent_launched`, and `azathoth agent launch` asks it.
- **`azathoth agent run` keeps an agent working.** It invokes the agent's
  loop workflow for it, waits `--every` seconds, and invokes it again,
  `--times` times or until stopped. Each failed invocation in a row
  doubles the wait, up to an hour or `--every` if longer, and a success
  starts it over. A paused agent's loop waits until the agent is resumed,
  and a stopped or ended one's loop ends. The loop is a command, here or
  on a remote, not a scheduler in the engine: what runs it, a terminal, a
  service manager or a scheduled task, is the operator's to choose.
- **An agent's runs read another agent's slice only by a grant.** `agents.grant`
  lets one agent's runs read another's slice, and `agents.revoke` takes it
  back, each the `manage_agents` action, audited as `agent_granted` and
  `agent_revoked`. Schema version 11 adds `agent_grants`, every grant and
  revocation, with who made it, when and why, never changed or removed.
  Neither agent may have been ended when a grant is made, and no agent is
  granted its own slice. `agents.grants` names the grants that stand of an
  agent, whose slices it reads and whose runs read its, the `read_agents`
  action. `azathoth agent grant`, `revoke` and `grants` ask them.
- **A step names the slice it reads by its agent's ID.** `context_get` and
  a declared `context` read take `slice` as `agent:` and another agent's
  ID, and read that agent's slice as it stands, with no tree's slice over
  it, while a grant lets the run's agent read it. What they read is
  filtered by the compartments the run's caller may see, as every read is.
  Without a grant the read fails, naming the grant to make. `context_set`
  never writes another agent's slice, granted or not. This amends ADR
  0174: an agent's slice is its own to write, and others read it only as
  an operator chose.

## Consequences

- Pausing an agent stops its whole tree within a layer of each run, and
  nothing in it fails or is retried for it. A child's step attempt runs
  again under its number when the root is resumed, so its child reads its
  own journal and carries on rather than starting over.
- Exit status 75 lets a script or a service manager tell a paused run,
  which resumes, from a failed one, which does not.
- Schema version 11 is unreleased, so `model_spend.agent_id`,
  `budgets.agent_id`, `spend_reservations.agent_id` and `agent_grants`
  join it rather than raising the version. A database made by an earlier
  1.8 development build must be made again.
- An agent's spend and an instance's are reported apart, and its billed
  and estimated cost stay apart as every spend does. A call is held back
  by any of its budgets it would cross: its run's, the instance's, or its
  agent's.
- A loop keeps working while its command runs. Stopping the command stops
  the loop and leaves the agent as it was, and the next `agent run` starts
  it again.
- Reading by a grant reads what stands at the read. A run records what it
  read of another agent's slice, as every read is recorded, and a revoked
  grant refuses the next read, never one already made.
- A grant is between agents, not callers. Who may grant is the remote's
  policy, as `manage_agents` is, and the team tier maps roles onto it.

## Alternatives Considered

### Run loops inside the engine

A scheduler in the engine would start each agent's loop with the instance.
But the engine runs no daemon of its own, and a loop living in a server
process would need its own way to start, stop and report. A command
leaves that to whatever already runs the operator's jobs, and runs on a
remote as every other command does.

### Write the loop as a workflow

A workflow that invokes its agent's loop and then itself would need no
command. But each invocation would be a child of the last, a tree that
grows for as long as the agent works, and a pause would stop all of it.

### Keep budgets per agent apart from the instance's

A table of agent caps beside the budgets would leave every budget as it
was. But a call would then be checked against two kinds of cap, and every
reader of budgets, the service API, the command line and the refusal,
would learn both. A budget that names an agent is a budget like any other.

### Let a grant write too

A grant that let one agent write another's slice would let agents hand
work to each other directly. But an agent's memory would no longer be its
own, and a read of it could no longer say which agent decided what. An
agent that wants another to act writes to its own slice, or the
instance's, and the other reads it.

### Grant by compartment rather than by agent

Filing an agent's values in compartments that another agent's caller may
see would need no grant. But compartments are for callers, and the engine
knows no users: a run's caller is who started it, not the agent it acts
for. A grant names what is shared and who shares it, and compartments
still filter what each caller sees.
