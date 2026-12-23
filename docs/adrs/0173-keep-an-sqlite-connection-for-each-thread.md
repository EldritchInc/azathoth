# ADR 0173: Keep an SQLite Connection for Each Thread

- Status: Accepted
- Date: 2026-12-23

## Context

Each SQLite transaction opened the file, put it in WAL mode if it was not,
began, committed and closed it again. On Linux that cost a few
milliseconds a write. On Windows it cost far more, and the suite's Windows
job had grown to 39 minutes against a 45-minute limit while Linux took
about four. The slowest tests were the ones that write many times: a
thousand submissions made again took 140 seconds on Windows and 5 on
Linux. Windows users of Azathoth pay the same price for each write.

A test that times two hundred write transactions and two hundred
read-only ones, reporting each median after the run, showed where the time
went. On Linux a write took about 3.2 ms and a read 0.08 ms when each
opened the file; on Windows the read costs as little as on Linux once the
file is not opened for it, and a write about 20 ms, nearly all of it the
wait for the disk on commit.

Defender scanned every file the Windows job wrote and every process it
started, and a worker that finished its own tests sat idle while another
still had a long file to run.

## Decision

- **A thread keeps one connection to a file.** Every `SQLiteDatabase` on a
  file shares, on each thread, one connection to it, and runs each of its
  transactions on it; a read-only transaction turns `query_only` off again
  when it ends. Transactions still take `BEGIN IMMEDIATE` to write and
  `BEGIN` under `query_only` to read, and still wait up to
  `BUSY_TIMEOUT_SECONDS` for another process's write lock.
- **A transaction inside another's gets a connection of its own.** A thread
  whose connection is in a transaction begun through another database on
  the file is given a second connection for this transaction alone, closed
  when it ends, as every transaction had before. A transaction inside one
  of the same database is still refused with `NestedTransactionError`.
- **`close()` closes the file.** It closes every connection this process
  holds to the file, through any database on it, each between its
  transactions: another thread's running transaction is waited for, and
  the closing thread's own is closed when it ends. SQLite must never have a
  connection closed under a statement it is running. Once every connection
  to a file is closed, its write-ahead log is empty.
- **Connections close when nothing uses them.** A connection closes when
  its thread ends. A file's connections close when no database on it is
  used any more, counted the next time the process opens a database or
  begins a transaction: a database's finalizer only notes that it ended,
  since a finalizer may run in the middle of any code, holding any lock.
- **A forked process opens its own.** A process forked from one that held a
  connection opens one of its own and never uses or closes its parent's.
  A connection whose transaction could not be rolled back is closed, and
  its thread opens another.
- **A file is copied, moved or replaced only once it is closed.** Until
  then what was last committed may still be in its write-ahead log, which
  SQLite names by the file's path and which a copy of the file alone
  leaves behind.
- **CI is cut where its time went, not split.** A Windows job turns off
  Defender's real-time scanning before it installs anything, and prints
  whether it is still on; a runner that refuses runs the job scanned. The
  suite runs with `--dist worksteal`, each worker taking tests another has
  yet to start once its own run out. Every test job stops after 25
  minutes. Each run reports, under "timings", what an SQLite transaction
  costs on its runner.

## Consequences

- The Windows job takes about 15 minutes. A thousand submissions made
  again take 27 seconds there, and a map over a hundred items 32 rather
  than 63. On Linux a write transaction takes about 0.8 ms and a read
  0.01 ms.
- A process holds a connection to each file it uses on each thread that
  uses it, each holding three open files: the file and WAL's two. A whole suite in one
  process stays well inside macOS's default of 256 open files.
- What a Windows write still costs is the wait for the disk on each
  commit. `PRAGMA synchronous = NORMAL` would end it, at the price of
  losing the last commits to a power cut or an operating system crash,
  though never the file; queuing writes, so that many commit at once, would
  end most of it without that price. Either is a later decision.
- A backup made by copying the file is made after the instance on it is
  closed, or through SQLite's backup API, which copies what the log holds
  too.

## Alternatives Considered

### Shard the Windows job

Three Windows jobs, each running a third of the suite, would each take a
third of the time. But each would install Azathoth again, a pull request
would wait on three jobs rather than one, and the cost of a write would be
left for Windows users to pay.

### Turn off waiting for the disk

`PRAGMA synchronous = NORMAL` under WAL ends the wait on commit, the largest
part of a Windows write. But a power cut or a crash of the operating
system could then lose the last commits, receipts and audit entries among
them. One connection a thread costs no durability.

### One connection a database

Each `SQLiteDatabase` keeping its own connection a thread was simpler. But
about thirty-five kinds of repository each keep a database, so a process
held about thirty-five connections a file, three open files each, and a
whole suite in one process ran out of macOS's 256. Nor did closing one
database close the file, so a copy made after an instance closed could
miss what another repository's connection still held in the log.

### Close connections from the finalizer

A database's finalizer closing its file's connections at once would close
them sooner. But a finalizer runs wherever the collector does, holding
whatever lock that code holds, and closing a file's connections takes the
lock that opening a database holds: the remote's tests hung on it.
