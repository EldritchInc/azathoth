# Agents

`azathoth.agents` keeps what an instance knows of its agents: each agent
as it stands, and every change ever made to one.

```python
from azathoth.agents import Agent, AgentChangeKind, AgentStatus
```

# An Agent

An agent is named by its ID, given when it is created and never reused,
and has a name of up to 255 characters, one line with no space around it.
It is `active` from its creation:

| Change | Made from | Leaves it |
| --- | --- | --- |
| `paused` | `active` | `paused` |
| `resumed` | `paused` or `stopped` | `active` |
| `stopped` | `active` or `paused` | `stopped` |
| `ended` | anything but `ended` | `ended` |

Ending is for ever. An ended agent keeps a tombstone, its `ending`: who
ended it, when, and the reason given, if one was. It is never changed
again: a change to it raises `AgentEndedError`, and one its status does not
allow raises `AgentChangeRefusedError`.

```text
Agent
├── id, name
├── status          active, paused, stopped or ended
├── revision        how many changes were made to it, its creation included
├── created_by      a run and maybe its step, an author, or no one named
├── created_at, changed_at
└── ending          an ended agent's tombstone: ended_by, ended_at, reason
```

# Changes

Every change, its creation included, is kept as an `AgentChange`: what it
did, the revision it raised the agent to, who made it, when, and the
reason given. None is ever changed or removed, so an agent's life can
always be read back, an ended one's too.

# Storage

`InMemoryAgentRepository` keeps agents in memory. `SqlAgentRepository`
keeps them in either database, in `agents`, each agent as its latest change
left it, and `agent_changes`, every change. Both join schema version 11.
`Repositories.agents` opens the store of an instance's database.
