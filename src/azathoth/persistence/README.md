# azathoth.persistence

`azathoth.persistence` is where Azathoth keeps its durable state: one SQLite
file, or one PostgreSQL database (ADR 0102, see
[Keep Durable State in PostgreSQL](../../../docs/adrs/0102-keep-durable-state-in-postgresql.md)).

Every repository is written once, against the `Database` protocol, and runs
on either database. SQLite stays the default: it needs no server and suits
one machine. PostgreSQL is for processes on several machines, or in several
containers, that share one store.

# Choosing a Database

`AZATHOTH_DATABASE` names the database. A value that starts with
`postgresql://` or `postgres://` names a PostgreSQL database; anything else,
including a Windows path with a drive letter, is the path of an SQLite file:

```bash
export AZATHOTH_DATABASE=/path/to/azathoth.db
export AZATHOTH_DATABASE=postgresql://azathoth:<PASSWORD>@db.example.com:5432/azathoth
```

`parse_database_location` turns the value into a `SQLiteLocation` or a
`PostgresLocation`.

The URL is a libpq connection URL, so its query parameters, such as
`sslmode=require` or `options=-csearch_path=azathoth`, reach the server
unchanged. Its credentials may sit in the URL, or in libpq's own places,
such as `PGPASSWORD` or a `.pgpass` file.

A URL may carry a password, so it is never shown as it is. `display()`, and
`redact_url` beneath it, remove the password and the `password`, `passfile`
and `sslpassword` parameters. Every message, including `azathoth init`'s,
names the database that way.

# The Driver

PostgreSQL needs psycopg 3, which the `postgres` extra installs:

```bash
python -m pip install "azathoth-ai[postgres]"
```

Importing `azathoth.persistence` imports nothing of psycopg; opening a
PostgreSQL database does. Without the extra, every command over a
PostgreSQL URL stops with:

```text
AZATHOTH_DATABASE names a PostgreSQL database, but psycopg is not installed; install azathoth-ai[postgres].
```

Azathoth supports PostgreSQL 15 and later, and CI tests 17.

# The Schema

A PostgreSQL database is created by `azathoth init`, and by nothing else.
`init` creates every table, records the schema's version, and installs the
standard tools. Several processes may run it at once: an advisory lock
serializes them, and the later ones find the schema already there. Running it
again is safe.

Every other command checks, once per process, that the database holds the
schema this Azathoth uses, and runs no DDL. A database that does not is
refused, and nothing is written:

```text
Database <URL> is not initialized; run azathoth init.
Database <URL> has schema version <FOUND>, but this Azathoth uses version <EXPECTED>; run azathoth init.
Database <URL> has schema version <FOUND>, newer than the version <EXPECTED> this Azathoth uses; upgrade Azathoth.
```

The version is `SCHEMA_VERSION`, kept in one row of the `azathoth_schema`
table.

`init` upgrades a database of an earlier version: it creates the tables that
version lacks, keeps every row it holds, records the new version, and marks
the database `upgraded to schema version <VERSION>`. It never initializes
over a newer schema. A version only adds tables. A table added later may
need rows for what the earlier tables hold, such as the lineage of revisions
imported before it existed: its backfill writes them, as part of the same
`init`, and writes nothing that is already there:

| Version | Adds |
| --- | --- |
| `1` | The tables of Azathoth 1.1. |
| `2` | `run_journal`, `run_leases` and `run_children`, which record a run while it executes so it can be resumed (ADR 0105). |
| `3` | `revision_lineage` and `model_portfolio_provenance`, which record where each revision sits in its lineage, who authored it, and who added each portfolio entry (ADR 0122). |
| `4` | `model_portfolio_policy_declarations`, which records who declared each portfolio entry's data policy, and when (ADR 0123). |
| `5` | `remote_tokens`, which keeps the digests of the bearer tokens a remote issues (ADR 0124). |
| `6` | `remote_portfolio_snapshots`, which keeps the last portfolio read from each remote, and when (ADR 0125). |
| `7` | `remotes`, which keeps the remotes an instance names, each with its URL and the variable its token is read from (ADR 0126). |
| `8` | `service_jobs`, `service_job_events` and `service_job_runners`, which keep the jobs a remote runs, the events each tells, and the runners that run them (ADR 0138). |
| `9` | `remote_token_commands`, which keeps the command each named remote's token is printed by, when one is (ADR 0141). |
| `10` | `replay_answers` and `replay_evicted_runs`, which keep where each answer a model gave is, by replay key, and the runs whose answers are never replayed (ADR 0153). |
| `11` | `tool_data_label_policies` and `tool_refused_side_effects`, which keep the labels of the data an operator declares each tool implementation may be given, and the side effects the instance refuses tools do, with who declared each and when (ADR 0163); `model_spend` and `spend_reservations`, the spend ledger of every model call the instance made, written as each is answered, and what is reserved for calls being asked; and `budgets` and `budget_settings`, the caps the operator sets on spend and the output allowance, with who set each and when (ADR 0164); and `wiki_subjects`, `wiki_submissions`, `wiki_submission_subjects`, `wiki_verdicts`, `wiki_claims` and `wiki_claim_ends`, the wiki's subjects, every submission with its evidence, every verdict, every accepted claim and when each stopped standing, none of them ever changed or removed; `wiki_claim_weights`, what weighing workflows made of each claim's evidence, a cache and never evidence; `wiki_grants`, the compartments the instance granted each caller; and `wiki_run_memory`, what each tree not started for production submitted, read by that tree alone (ADR 0165); `wiki_evidence`, each item of evidence once where it was submitted, the wiki or one tree, with how often it was seen; and `wiki_submission_keys`, the submission each step attempt's key answers with, the same submission made again being kept once and counted; how often each was seen or made being the one thing updated in place (ADR 0166); and `wiki_claims.links_to`, the subject a claim links its subject to, indexed so a page finds the claims linking to it (ADR 0167); and `wiki_workflows`, every naming of the wiki's judge and weigher and the models each may use, with who named it and when, `wiki_judging_attempts`, every judge run that came to no verdict, `wiki_weighing_attempts`, every weigher run that came to no weight, and `wiki_rejudgings`, every submission made again to be judged again with the verdict that broke and why; and `wiki_claim_weights.seen`, how often a weight's evidence was seen when it was weighed (ADR 0169); `wiki_revision`, the wiki's revision, raised by every change to it, `wiki_embedding_settings`, every naming of the embedding model recall uses, and `wiki_embeddings`, each text's vector once per model (ADR 0170); and `context_values` and `context_writes`, the mutable context's value of each key in each slice, and every set and unset ever made, none of them changed or removed (ADR 0172); and `agents` and `agent_changes`, each agent as its latest change left it, and every change ever made to one, never changed or removed (ADR 0174); and `agent_grants`, every grant and revocation of one agent's runs reading another's slice, never changed or removed (ADR 0175); and `context_workflows`, every naming of the context's compactor, with who made it and when, `context_compactions`, each compaction of a slice from when it started, and `context_compaction_attempts`, every compactor run that came to no compaction (ADR 0176). |
| `12` | `run_agents`, the agent each kept run's tree acts for, or none, and its tree's root run, indexed by agent so an agent's runs are listed without reading every run; initializing indexes every run kept before it (ADR 0178). |

An SQLite file needs no `init` to be used: each repository creates its
tables when it opens the file, so a file of an earlier version gains the
tables it lacks, and their backfilled rows, when they are first used, and a
file from before 1.1 is
upgraded in place, as it always has been. `init` still installs the standard tools into it.

## Tables

`SCHEMA_TABLES` holds every table, in the order `init` creates them:

| Table | Kept by |
| --- | --- |
| `workflow_specification_revisions` | `azathoth.workflows` |
| `workflow_production_states` | `azathoth.workflows` |
| `workflow_production_revisions` | `azathoth.workflows` |
| `workflow_runs` | `azathoth.workflows` |
| `workflow_run_evaluations` | `azathoth.workflows` |
| `workflow_run_feedback` | `azathoth.workflows` |
| `workflow_experiments` | `azathoth.workflows` |
| `workflow_experiment_observations` | `azathoth.workflows` |
| `workflow_benchmark_executions` | `azathoth.workflows` |
| `workflow_benchmark_execution_cases` | `azathoth.workflows` |
| `production_invocations` | `azathoth.workflows` |
| `production_invocation_results` | `azathoth.workflows` |
| `production_invocation_runs` | `azathoth.workflows` |
| `tool_definitions` | `azathoth.tools` |
| `tool_implementations` | `azathoth.tools` |
| `tool_test_cases` | `azathoth.tools` |
| `tool_document_revisions` | `azathoth.tools` |
| `benchmark_dataset_revisions` | `azathoth.evaluation` |
| `goals` | `azathoth.goals` |
| `judge_rotation_entries` | `azathoth.evaluation` |
| `models` | `azathoth.providers` |
| `model_portfolio_entries` | `azathoth.providers` |
| `provider_model_observations` | `azathoth.providers` |
| `content_blobs` | `azathoth.inputs` |
| `run_journal` | `azathoth.workflows` |
| `run_leases` | `azathoth.workflows` |
| `run_children` | `azathoth.workflows` |
| `revision_lineage` | `azathoth.revisions` |
| `model_portfolio_provenance` | `azathoth.providers` |
| `model_portfolio_policy_declarations` | `azathoth.providers` |
| `remote_tokens` | `azathoth.remote` |
| `remote_portfolio_snapshots` | `azathoth.remote` |
| `remotes` | `azathoth.remote` |
| `service_jobs` | `azathoth.remote.jobs` |
| `service_job_events` | `azathoth.remote.jobs` |
| `service_job_runners` | `azathoth.remote.jobs` |
| `remote_token_commands` | `azathoth.remote` |
| `replay_answers` | `azathoth.workflows` |
| `replay_evicted_runs` | `azathoth.workflows` |
| `tool_data_label_policies` | `azathoth.tools` |
| `tool_refused_side_effects` | `azathoth.tools` |
| `model_spend` | `azathoth.budgets` |
| `spend_reservations` | `azathoth.budgets` |
| `budgets` | `azathoth.budgets` |
| `budget_settings` | `azathoth.budgets` |
| `wiki_subjects` | `azathoth.wiki` |
| `wiki_submissions` | `azathoth.wiki` |
| `wiki_submission_subjects` | `azathoth.wiki` |
| `wiki_verdicts` | `azathoth.wiki` |
| `wiki_claims` | `azathoth.wiki` |
| `wiki_claim_ends` | `azathoth.wiki` |
| `wiki_claim_weights` | `azathoth.wiki` |
| `wiki_grants` | `azathoth.wiki` |
| `wiki_evidence` | `azathoth.wiki` |
| `wiki_submission_keys` | `azathoth.wiki` |
| `wiki_run_memory` | `azathoth.wiki` |
| `wiki_workflows` | `azathoth.wiki` |
| `wiki_judging_attempts` | `azathoth.wiki` |
| `wiki_weighing_attempts` | `azathoth.wiki` |
| `wiki_rejudgings` | `azathoth.wiki` |
| `wiki_revision` | `azathoth.wiki` |
| `wiki_embedding_settings` | `azathoth.wiki` |
| `wiki_embeddings` | `azathoth.wiki` |
| `context_values` | `azathoth.mutable_context` |
| `context_writes` | `azathoth.mutable_context` |
| `agents` | `azathoth.agents` |
| `agent_changes` | `azathoth.agents` |
| `agent_grants` | `azathoth.agents` |
| `context_workflows` | `azathoth.mutable_context` |
| `context_compactions` | `azathoth.mutable_context` |
| `context_compaction_attempts` | `azathoth.mutable_context` |
| `run_agents` | `azathoth.workflows` |

Documents and evidence stay JSON text, never `JSONB`, so what Azathoth reads
back is byte for byte what it wrote, and digests over it hold in either
database.

# Writing SQL Once

A statement is written once, with `?` parameters. On PostgreSQL, each `?`
outside a quoted string becomes `%s`, and each `%` is escaped.

A table is written once too, as a `Table` of `CREATE … IF NOT EXISTS`
statements. Where the two databases spell a column type differently, the
statement uses a token:

| Token | SQLite | PostgreSQL |
| --- | --- | --- |
| `{sequence}` | `INTEGER PRIMARY KEY AUTOINCREMENT` | `BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY` |
| `{blob}` | `BLOB` | `BYTEA` |

The SQL itself is the subset the two share: no `GROUP BY` over columns that
are not grouped, no `INSERT OR IGNORE` (use `ON CONFLICT … DO NOTHING`), and
values read back through `require_text` and `require_integer`, which accept
what either driver returns.

A broken constraint raises one `IntegrityError` on either database, so a
repository maps a duplicate once. On PostgreSQL, a failed statement aborts
its transaction, so a repository that checks what a duplicate collided with
does so in a new one.

# Transactions and Locks

`Database.transaction()` runs a block as one transaction, committed when the
block returns and rolled back when it raises. `transaction(lock=table)`
also serializes the writers of one table, such as the revisions of one
specification, which are numbered in order. `transaction(read_only=True)`
only reads, and takes no lock:

| Database | A locked transaction | A read-only transaction |
| --- | --- | --- |
| SQLite | `BEGIN IMMEDIATE`, as every SQLite transaction that may write is | `BEGIN`, deferred, under `PRAGMA query_only` |
| PostgreSQL | `LOCK TABLE … IN EXCLUSIVE MODE`, which never blocks readers | `BEGIN READ ONLY` |

Every SQLite transaction that may write begins immediately, taking the
file's write lock, and waits up to 30 seconds for another process's
transaction to commit. A transaction that began deferred and then wrote
would be refused at once, without waiting, whenever another process was
writing the file, so the processes that share one, such as the children
`map_workflow` runs side by side (ADR 0106), would fail each other. Taking
the lock first makes them take turns.

An SQLite file is put in WAL mode the first time Azathoth opens it, and
keeps it; the file gains `-wal` and `-shm` files beside it while it is open.
What was last committed may be in the `-wal` file until every connection
to the file is closed, so a file is copied, moved or replaced only once
the instance on it is closed, or copied through SQLite's backup API.
In WAL mode a read-only transaction never waits for a writer, and a writer
never waits for it: each reader sees what was committed when it began
reading. WAL needs every process to be on the machine that holds the file,
so an SQLite database is never kept on a network share.

A write in a read-only transaction raises `ReadOnlyTransactionError` on
either database, and the transaction rolls back. A transaction asked both
to lock a table and to only read is refused with a `ValueError`.

`Session.execute` returns the rows a statement changed; `fetchone` and
`fetchall` return rows of plain values.

# Connections

A PostgreSQL database keeps a pool of connections, shared by every
repository over the same URL and every thread of the process. Each
transaction borrows a connection of its own and gives it back when it
commits or rolls back, so transactions on different threads, such as a
remote's requests or a run's lease renewal (ADR 0105), run together.

| Setting | Default | What it bounds |
| --- | --- | --- |
| `pool_size` | 8 | the connections open at once |
| `wait_seconds` | 30 | how long a transaction waits for one to be given back |

Connections are opened as they are first needed, and idle ones are kept
for the next transaction. A connection found closed or broken, such as one
the server dropped while it sat idle, is replaced before a transaction
begins on it, and one whose commit or rollback failed is closed. A
transaction that waits `wait_seconds` and still finds every connection in
use raises `DatabaseBusyError`.

Each thread keeps one connection to an SQLite file, shared by every
`SQLiteDatabase` on it, and runs each of its transactions on it, so a
transaction does not pay to open the file ([ADR 0173](../../../docs/adrs/0173-keep-an-sqlite-connection-for-each-thread.md)). A
transaction begun inside another database's on the same file, on the same
thread, is given a connection of its own for its length. A thread's
connection closes when the thread ends, and a file's connections close once
no database on it is used, counted the next time the process opens a
database or begins a transaction. A process forked from one that held a
connection opens its own and never touches its parent's.

A transaction is never begun inside another of the same database on the
same thread, on either database: it raises `NestedTransactionError`. The inner one would hold a
connection of its own, so it would not see the outer one's writes, and
could wait on its locks forever.

`close` closes the idle connections at once, and each one in use when it is
given back; the next transaction opens a connection afresh. On SQLite it
closes every connection the process holds to the file, through any
database on it, each once its transaction ends, which leaves the file's
`-wal` empty.

# Opening the Repositories

`azathoth.persistence.repositories` composes every repository of one
database. It imports Azathoth's domain packages, which import
`azathoth.persistence` themselves, so it is imported by its full name:

```python
from azathoth.persistence.repositories import close_postgres_databases, open_repositories

repositories = open_repositories("postgresql://azathoth@db.example.com/azathoth")

try:
    workflows = repositories.workflows.specifications()
finally:
    close_postgres_databases()
```

`open_repositories` takes a location, a URL or a path. Nothing is opened
until a repository is first used, and each is opened once. An SQLite file is
served by the `SQLite…` repositories, which keep their in-place migrations; a
PostgreSQL database by the shared `Sql…` repositories over one
`PostgresDatabase`.

`close_postgres_databases` closes every PostgreSQL connection the process
opened. The CLI calls it when each command ends.

# Testing

`tests/persistence` runs every repository against SQLite, and against
PostgreSQL when `AZATHOTH_TEST_POSTGRES_URL` names a server. Each test gets
a schema of its own, dropped when it ends. See
[PostgreSQL Tests](../../../CONTRIBUTING.md#postgresql-tests).
