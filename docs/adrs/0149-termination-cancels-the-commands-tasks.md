# ADR 0149: Termination Cancels the Command's Tasks, Not asyncio's

- Status: Accepted
- Date: 2026-12-01

## Context

SIGTERM stops a command that is executing a run: the run releases its lease
and the command exits with status 143 (ADR 0105). Inside an event loop, the
handler cancelled every task of the loop, so each unwound through its own
cleanup.

Every task includes the ones asyncio runs for itself. When a process starts,
asyncio connects its pipes in a task of its own, and reports the process's
exit only once every pipe has connected and closed. A SIGTERM that arrived
after a tool's process started and before its pipes connected cancelled
that task before it ran. The step's cleanup killed the process and waited
for its exit, which on Python 3.11 and 3.12 was never reported, so the
command waited for ever. CI saw it as `job run` not stopping within 30
seconds; signalled inside that window on purpose, it hangs on 3.11 and 3.12
every time, and not on 3.13.

asyncio itself, on Ctrl-C, cancels only the main task, never its own.

## Decision

SIGTERM cancels every task of the command and none of asyncio's. A task is
asyncio's own when its coroutine is defined in the asyncio package. The
command's tasks that await one of asyncio's cancel what they await, as
cancellation always does, so asyncio's tasks are finished by the code that
owns them: a process whose start was interrupted is killed, its exit is
reported, and the command exits with status 143 at once.

Nothing else about termination changes: a second SIGTERM, or one outside an
event loop, raises `CommandTerminated` where the command is.

## Consequences

### Positive

- A command terminated as a tool's process starts stops at once, on every
  supported Python, and leaves no process behind.
- The rule is the one asyncio follows for Ctrl-C: cancel what the program
  owns, and let cancellation reach the rest through what awaits it.

### Negative

- A task the command started directly on one of asyncio's coroutines, such
  as `asyncio.sleep`, is not cancelled by the sweep. It is cancelled when
  something awaiting it is, or when `asyncio.run` ends and cancels what is
  left.
- Which tasks are asyncio's is decided by where their coroutine is defined,
  a fact of asyncio's layout rather than a promise of its API.

## Alternatives Considered

### Cancel only the main task

Rejected for now. It is exactly what asyncio does for Ctrl-C, but the
handler cannot see which task `asyncio.run` started, so every command would
need to run its coroutine through a runner of ours that records it. That is
more code for the same result.

### Wait for the process with a timeout

Rejected. A bounded wait would only turn a hang into a slow stop, and would
leave the process's pipes and its exit unreported.

### Require Python 3.13

Rejected. Azathoth supports 3.11 and 3.12, and the hang is ours to avoid:
cancelling asyncio's internal tasks is what exposed it.
