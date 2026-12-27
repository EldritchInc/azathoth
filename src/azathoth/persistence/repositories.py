"""Every repository of one database, composed in one place (ADR 0102).

This module imports Azathoth's domain packages, which import
`azathoth.persistence` themselves, so `azathoth.persistence` does not import
it: import it as `azathoth.persistence.repositories`.
"""

from collections.abc import Callable
from functools import cached_property
from pathlib import Path
from typing import Final

from azathoth.agents import (
    AGENT_TABLES,
    AgentRepository,
    SqlAgentRepository,
    SQLiteAgentRepository,
)
from azathoth.budgets import (
    BUDGET_TABLES,
    MODEL_SPEND_TABLES,
    BudgetRepository,
    ModelSpendRepository,
    SqlBudgetRepository,
    SQLiteBudgetRepository,
    SQLiteModelSpendRepository,
    SqlModelSpendRepository,
)
from azathoth.evaluation import (
    BENCHMARK_TABLES,
    JUDGE_ROTATION_TABLES,
    BenchmarkRepository,
    JudgeRotationRepository,
    SqlBenchmarkRepository,
    SQLiteBenchmarkRepository,
    SQLiteJudgeRotationRepository,
    SqlJudgeRotationRepository,
)
from azathoth.goals import GOAL_TABLES, GoalRepository, SqlGoalRepository, SQLiteGoalRepository
from azathoth.inputs import CONTENT_TABLES, ContentStore, SqlContentStore, SQLiteContentStore
from azathoth.mutable_context import (
    COMPACTION_TABLES,
    CONTEXT_TABLES,
    ContextCompactions,
    ContextRepository,
    ContextWorkflows,
    SqlContextCompactions,
    SqlContextRepository,
    SqlContextWorkflows,
    SQLiteContextCompactions,
    SQLiteContextRepository,
    SQLiteContextWorkflows,
)
from azathoth.persistence.database import Database, Table
from azathoth.persistence.location import (
    DatabaseLocation,
    PostgresLocation,
    SQLiteLocation,
    parse_database_location,
)
from azathoth.persistence.postgres import PostgresDatabase
from azathoth.persistence.sqlite import SQLiteDatabase
from azathoth.providers import (
    MODEL_PORTFOLIO_POLICY_TABLES,
    MODEL_PORTFOLIO_PROVENANCE_TABLES,
    MODEL_PORTFOLIO_TABLES,
    MODEL_TABLES,
    PROVIDER_MODEL_OBSERVATION_TABLES,
    ModelPortfolioRepository,
    ModelRepository,
    ProviderModelObservationRepository,
    SQLiteModelPortfolioRepository,
    SQLiteModelRepository,
    SQLiteProviderModelObservationRepository,
    SqlModelPortfolioRepository,
    SqlModelRepository,
    SqlProviderModelObservationRepository,
)
from azathoth.remote import (
    REMOTE_PORTFOLIO_SNAPSHOT_TABLES,
    REMOTE_TABLES,
    REMOTE_TOKEN_COMMAND_TABLES,
    REMOTE_TOKEN_TABLES,
    RemotePortfolioSnapshotRepository,
    RemoteRepository,
    RemoteTokenRepository,
    SQLiteRemotePortfolioSnapshotRepository,
    SQLiteRemoteRepository,
    SQLiteRemoteTokenRepository,
    SqlRemotePortfolioSnapshotRepository,
    SqlRemoteRepository,
    SqlRemoteTokenRepository,
)
from azathoth.remote.jobs import SERVICE_JOB_TABLES, ServiceJobRepository, SqlServiceJobRepository
from azathoth.revisions import REVISION_LINEAGE_TABLES
from azathoth.tools import (
    TOOL_POLICY_TABLES,
    TOOL_TABLES,
    SQLiteToolPolicyRepository,
    SQLiteToolRepository,
    SqlToolPolicyRepository,
    SqlToolRepository,
    ToolContentAccess,
    ToolPolicyRepository,
    ToolRepository,
)
from azathoth.wiki import (
    WIKI_TABLES,
    CompartmentGrants,
    RunMemory,
    SqlCompartmentGrants,
    SQLiteCompartmentGrants,
    SQLiteRunMemory,
    SQLiteWikiEmbeddings,
    SQLiteWikiJudgingAttempts,
    SQLiteWikiRepository,
    SQLiteWikiWeighingAttempts,
    SQLiteWikiWorkflows,
    SqlRunMemory,
    SqlWikiEmbeddings,
    SqlWikiJudgingAttempts,
    SqlWikiRepository,
    SqlWikiWeighingAttempts,
    SqlWikiWorkflows,
    WikiEmbeddings,
    WikiJudgingAttempts,
    WikiRepository,
    WikiWeighingAttempts,
    WikiWorkflows,
)
from azathoth.workflows import (
    PRODUCTION_INVOCATION_RUN_TABLES,
    PRODUCTION_INVOCATION_TABLES,
    REPLAY_ANSWER_TABLES,
    RUN_AGENT_TABLES,
    RUN_PROGRESS_TABLES,
    WORKFLOW_BENCHMARK_EXECUTION_TABLES,
    WORKFLOW_EXPERIMENT_TABLES,
    WORKFLOW_PRODUCTION_REVISION_TABLES,
    WORKFLOW_PRODUCTION_STATE_TABLES,
    WORKFLOW_RUN_EVALUATION_TABLES,
    WORKFLOW_RUN_FEEDBACK_TABLES,
    WORKFLOW_RUN_TABLES,
    WORKFLOW_SPECIFICATION_TABLES,
    ProductionInvocationRepository,
    ProductionInvocationRunRepository,
    ReplayAnswerRepository,
    RunChildRepository,
    RunJournalRepository,
    RunLeaseRepository,
    SQLiteProductionInvocationRepository,
    SQLiteProductionInvocationRunRepository,
    SQLiteReplayAnswerRepository,
    SQLiteWorkflowBenchmarkExecutionRepository,
    SQLiteWorkflowExperimentRepository,
    SQLiteWorkflowProductionRevisionRepository,
    SQLiteWorkflowProductionStateRepository,
    SQLiteWorkflowRepository,
    SQLiteWorkflowRunEvaluationRepository,
    SQLiteWorkflowRunFeedbackRepository,
    SQLiteWorkflowRunRepository,
    SqlProductionInvocationRepository,
    SqlProductionInvocationRunRepository,
    SqlReplayAnswerRepository,
    SqlRunChildRepository,
    SqlRunJournalRepository,
    SqlRunLeaseRepository,
    SqlWorkflowBenchmarkExecutionRepository,
    SqlWorkflowExperimentRepository,
    SqlWorkflowProductionRevisionRepository,
    SqlWorkflowProductionStateRepository,
    SqlWorkflowRepository,
    SqlWorkflowRunEvaluationRepository,
    SqlWorkflowRunFeedbackRepository,
    SqlWorkflowRunRepository,
    WorkflowBenchmarkExecutionRepository,
    WorkflowExperimentRepository,
    WorkflowProductionRevisionRepository,
    WorkflowProductionStateRepository,
    WorkflowRepository,
    WorkflowRunEvaluationRepository,
    WorkflowRunFeedbackRepository,
    WorkflowRunRepository,
    journaled_extractions,
    journaled_initial_context,
)

SCHEMA_TABLES: Final[tuple[Table, ...]] = (
    *WORKFLOW_SPECIFICATION_TABLES,
    *WORKFLOW_PRODUCTION_STATE_TABLES,
    *WORKFLOW_PRODUCTION_REVISION_TABLES,
    *WORKFLOW_RUN_TABLES,
    *WORKFLOW_RUN_EVALUATION_TABLES,
    *WORKFLOW_RUN_FEEDBACK_TABLES,
    *WORKFLOW_EXPERIMENT_TABLES,
    *WORKFLOW_BENCHMARK_EXECUTION_TABLES,
    *PRODUCTION_INVOCATION_TABLES,
    *PRODUCTION_INVOCATION_RUN_TABLES,
    *TOOL_TABLES,
    *BENCHMARK_TABLES,
    *GOAL_TABLES,
    *JUDGE_ROTATION_TABLES,
    *MODEL_TABLES,
    *MODEL_PORTFOLIO_TABLES,
    *PROVIDER_MODEL_OBSERVATION_TABLES,
    *CONTENT_TABLES,
    *RUN_PROGRESS_TABLES,
    *REVISION_LINEAGE_TABLES,
    *MODEL_PORTFOLIO_PROVENANCE_TABLES,
    *MODEL_PORTFOLIO_POLICY_TABLES,
    *REMOTE_TOKEN_TABLES,
    *REMOTE_PORTFOLIO_SNAPSHOT_TABLES,
    *REMOTE_TABLES,
    *SERVICE_JOB_TABLES,
    *REMOTE_TOKEN_COMMAND_TABLES,
    *REPLAY_ANSWER_TABLES,
    *TOOL_POLICY_TABLES,
    *MODEL_SPEND_TABLES,
    *BUDGET_TABLES,
    *WIKI_TABLES,
    *CONTEXT_TABLES,
    *AGENT_TABLES,
    *COMPACTION_TABLES,
    *RUN_AGENT_TABLES,
)
"""Every table of the schema, in the order `initialize` creates them.

Production invocations come before their results, whose foreign key needs
them. The tables a version added come after every table of the versions
before it.
"""


class Repositories:
    """Every repository of one database, each opened the first time it is used.

    An SQLite database is served by the SQLite repositories, which keep the
    in-place migrations of databases from before 1.1. A PostgreSQL database
    is served by the shared repositories over one `PostgresDatabase`.
    """

    def __init__(
        self,
        location: DatabaseLocation,
        database: Database,
        *,
        content: Callable[[], ContentStore] | None = None,
    ) -> None:
        """Compose the repositories of one database.

        `content` makes the content store, when it is kept elsewhere than in
        the database, as in S3 (ADR 0108); it is called the first time the
        store is used.
        """

        self._location = location
        self._database = database
        self._content = content

    @property
    def location(
        self,
    ) -> DatabaseLocation:
        """Return where the database is."""

        return self._location

    @property
    def database(
        self,
    ) -> Database:
        """Return the database the repositories keep their tables in."""

        return self._database

    @property
    def _sqlite_path(
        self,
    ) -> Path | None:
        """Return the SQLite file, or None for PostgreSQL."""

        return self._location.path if isinstance(self._location, SQLiteLocation) else None

    @cached_property
    def workflows(
        self,
    ) -> WorkflowRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowRepository(path)
            if path is not None
            else SqlWorkflowRepository(self._database)
        )

    @cached_property
    def production_states(
        self,
    ) -> WorkflowProductionStateRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowProductionStateRepository(path)
            if path is not None
            else SqlWorkflowProductionStateRepository(self._database)
        )

    @cached_property
    def production_revisions(
        self,
    ) -> WorkflowProductionRevisionRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowProductionRevisionRepository(path)
            if path is not None
            else SqlWorkflowProductionRevisionRepository(self._database)
        )

    @cached_property
    def runs(
        self,
    ) -> WorkflowRunRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowRunRepository(path)
            if path is not None
            else SqlWorkflowRunRepository(self._database)
        )

    @cached_property
    def run_evaluations(
        self,
    ) -> WorkflowRunEvaluationRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowRunEvaluationRepository(path)
            if path is not None
            else SqlWorkflowRunEvaluationRepository(self._database)
        )

    @cached_property
    def feedback(
        self,
    ) -> WorkflowRunFeedbackRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowRunFeedbackRepository(path)
            if path is not None
            else SqlWorkflowRunFeedbackRepository(self._database)
        )

    @cached_property
    def tool_policies(
        self,
    ) -> ToolPolicyRepository:
        """Return where what the operator declares of each tool is kept (ADR 0163)."""

        path = self._sqlite_path

        return (
            SQLiteToolPolicyRepository(path)
            if path is not None
            else SqlToolPolicyRepository(self._database)
        )

    @cached_property
    def model_spend(
        self,
    ) -> ModelSpendRepository:
        """Return the spend ledger: every model call this instance made (ADR 0164)."""

        path = self._sqlite_path

        return (
            SQLiteModelSpendRepository(path)
            if path is not None
            else SqlModelSpendRepository(self._database)
        )

    @cached_property
    def budgets(
        self,
    ) -> BudgetRepository:
        """Return where the caps the operator sets on spend are kept (ADR 0164)."""

        path = self._sqlite_path

        return (
            SQLiteBudgetRepository(path)
            if path is not None
            else SqlBudgetRepository(self._database)
        )

    @cached_property
    def wiki(
        self,
    ) -> WikiRepository:
        """Return where the wiki is kept: subjects, submissions, verdicts and claims (ADR 0165)."""

        path = self._sqlite_path

        return SQLiteWikiRepository(path) if path is not None else SqlWikiRepository(self._database)

    @cached_property
    def wiki_grants(
        self,
    ) -> CompartmentGrants:
        """Return the compartments the instance granted each principal (ADR 0165)."""

        path = self._sqlite_path

        return (
            SQLiteCompartmentGrants(path)
            if path is not None
            else SqlCompartmentGrants(self._database)
        )

    @cached_property
    def wiki_workflows(
        self,
    ) -> WikiWorkflows:
        """Return every naming of the wiki's judge and weigher, and their models (ADR 0169)."""

        path = self._sqlite_path

        return SQLiteWikiWorkflows(path) if path is not None else SqlWikiWorkflows(self._database)

    @cached_property
    def wiki_judging_attempts(
        self,
    ) -> WikiJudgingAttempts:
        """Return the wiki judge's attempts that came to no verdict (ADR 0169)."""

        path = self._sqlite_path

        return (
            SQLiteWikiJudgingAttempts(path)
            if path is not None
            else SqlWikiJudgingAttempts(self._database)
        )

    @cached_property
    def wiki_weighing_attempts(
        self,
    ) -> WikiWeighingAttempts:
        """Return the wiki weigher's attempts that came to no weight (ADR 0169)."""

        path = self._sqlite_path

        return (
            SQLiteWikiWeighingAttempts(path)
            if path is not None
            else SqlWikiWeighingAttempts(self._database)
        )

    @cached_property
    def wiki_embeddings(
        self,
    ) -> WikiEmbeddings:
        """Return the wiki's embedding model and the vectors it gave (ADR 0170)."""

        path = self._sqlite_path

        return SQLiteWikiEmbeddings(path) if path is not None else SqlWikiEmbeddings(self._database)

    @cached_property
    def context(
        self,
    ) -> ContextRepository:
        """Return where the mutable context is kept: its values, and every write (ADR 0172)."""

        path = self._sqlite_path

        return (
            SQLiteContextRepository(path)
            if path is not None
            else SqlContextRepository(self._database)
        )

    @cached_property
    def context_workflows(
        self,
    ) -> ContextWorkflows:
        """Return every naming of the context's compactor (ADR 0176)."""

        path = self._sqlite_path

        return (
            SQLiteContextWorkflows(path)
            if path is not None
            else SqlContextWorkflows(self._database)
        )

    @cached_property
    def context_compactions(
        self,
    ) -> ContextCompactions:
        """Return every compaction of each slice of the context, and their attempts (ADR 0176)."""

        path = self._sqlite_path

        return (
            SQLiteContextCompactions(path)
            if path is not None
            else SqlContextCompactions(self._database)
        )

    @cached_property
    def agents(
        self,
    ) -> AgentRepository:
        """Return where agents are kept: each as it stands, and every change to one (ADR 0174)."""

        path = self._sqlite_path

        return (
            SQLiteAgentRepository(path) if path is not None else SqlAgentRepository(self._database)
        )

    @cached_property
    def run_memory(
        self,
    ) -> RunMemory:
        """Return where each tree not started for production keeps what it submitted (ADR 0165)."""

        path = self._sqlite_path

        return SQLiteRunMemory(path) if path is not None else SqlRunMemory(self._database)

    @cached_property
    def replay_answers(
        self,
    ) -> ReplayAnswerRepository:
        """Return where the answers models gave are kept, by replay key (ADR 0153)."""

        path = self._sqlite_path

        return (
            SQLiteReplayAnswerRepository(path)
            if path is not None
            else SqlReplayAnswerRepository(self._database)
        )

    @cached_property
    def experiments(
        self,
    ) -> WorkflowExperimentRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowExperimentRepository(path)
            if path is not None
            else SqlWorkflowExperimentRepository(self._database)
        )

    @cached_property
    def benchmark_executions(
        self,
    ) -> WorkflowBenchmarkExecutionRepository:
        path = self._sqlite_path

        return (
            SQLiteWorkflowBenchmarkExecutionRepository(path)
            if path is not None
            else SqlWorkflowBenchmarkExecutionRepository(self._database)
        )

    @cached_property
    def invocations(
        self,
    ) -> ProductionInvocationRepository:
        path = self._sqlite_path

        return (
            SQLiteProductionInvocationRepository(path)
            if path is not None
            else SqlProductionInvocationRepository(self._database)
        )

    @cached_property
    def invocation_runs(
        self,
    ) -> ProductionInvocationRunRepository:
        path = self._sqlite_path

        return (
            SQLiteProductionInvocationRunRepository(path)
            if path is not None
            else SqlProductionInvocationRunRepository(self._database)
        )

    @cached_property
    def run_journal(
        self,
    ) -> RunJournalRepository:
        """Return the journals of runs while they execute (ADR 0105).

        Its tables are new in schema version 2, so one repository serves
        either database: an SQLite file gains them when it is first opened.
        """

        return SqlRunJournalRepository(self._database)

    @cached_property
    def run_children(
        self,
    ) -> RunChildRepository:
        """Return the index of the runs each step of another run started (ADR 0105)."""

        return SqlRunChildRepository(self._database)

    @cached_property
    def run_leases(
        self,
    ) -> RunLeaseRepository:
        """Return the leases on runs while they execute (ADR 0105)."""

        return SqlRunLeaseRepository(self._database)

    @cached_property
    def tools(
        self,
    ) -> ToolRepository:
        path = self._sqlite_path

        return SQLiteToolRepository(path) if path is not None else SqlToolRepository(self._database)

    @cached_property
    def benchmarks(
        self,
    ) -> BenchmarkRepository:
        path = self._sqlite_path

        return (
            SQLiteBenchmarkRepository(path)
            if path is not None
            else SqlBenchmarkRepository(self._database)
        )

    @cached_property
    def goals(
        self,
    ) -> GoalRepository:
        path = self._sqlite_path

        return SQLiteGoalRepository(path) if path is not None else SqlGoalRepository(self._database)

    @cached_property
    def judges(
        self,
    ) -> JudgeRotationRepository:
        path = self._sqlite_path

        return (
            SQLiteJudgeRotationRepository(path)
            if path is not None
            else SqlJudgeRotationRepository(self._database)
        )

    @cached_property
    def models(
        self,
    ) -> ModelRepository:
        path = self._sqlite_path

        return (
            SQLiteModelRepository(path) if path is not None else SqlModelRepository(self._database)
        )

    @cached_property
    def portfolio(
        self,
    ) -> ModelPortfolioRepository:
        path = self._sqlite_path

        return (
            SQLiteModelPortfolioRepository(path)
            if path is not None
            else SqlModelPortfolioRepository(self._database)
        )

    @cached_property
    def remote_tokens(
        self,
    ) -> RemoteTokenRepository:
        path = self._sqlite_path

        return (
            SQLiteRemoteTokenRepository(path)
            if path is not None
            else SqlRemoteTokenRepository(self._database)
        )

    @cached_property
    def remote_portfolio_snapshots(
        self,
    ) -> RemotePortfolioSnapshotRepository:
        path = self._sqlite_path

        return (
            SQLiteRemotePortfolioSnapshotRepository(path)
            if path is not None
            else SqlRemotePortfolioSnapshotRepository(self._database)
        )

    @cached_property
    def remotes(
        self,
    ) -> RemoteRepository:
        path = self._sqlite_path

        return (
            SQLiteRemoteRepository(path)
            if path is not None
            else SqlRemoteRepository(self._database)
        )

    @cached_property
    def service_jobs(
        self,
    ) -> ServiceJobRepository:
        """Return the jobs a remote runs, their events, and its runners (ADR 0138).

        Its tables are new in schema version 8, so one repository serves
        either database: an SQLite file gains them when it is first opened.
        """

        return SqlServiceJobRepository(self._database)

    @cached_property
    def provider_observations(
        self,
    ) -> ProviderModelObservationRepository:
        path = self._sqlite_path

        return (
            SQLiteProviderModelObservationRepository(path)
            if path is not None
            else SqlProviderModelObservationRepository(self._database)
        )

    @cached_property
    def content(
        self,
    ) -> ContentStore:
        if self._content is not None:
            return self._content()

        path = self._sqlite_path

        return SQLiteContentStore(path) if path is not None else SqlContentStore(self._database)

    @cached_property
    def tool_content(
        self,
    ) -> ToolContentAccess:
        """Return what tools' content inputs and prompts are given from (ADR 0114).

        The content is this content store's, a run's received content is read
        from the initial contexts its journal and its ancestors' record, and
        the extractions it kept from its journal's committed layers (ADR 0116).
        """

        journal = self.run_journal

        return ToolContentAccess(
            store=self.content,
            initial_context=lambda run_id: journaled_initial_context(journal, run_id),
            kept_extractions=lambda run_id: journaled_extractions(journal, run_id),
        )


_POSTGRES_DATABASES: dict[PostgresLocation, PostgresDatabase] = {}


def postgres_database(
    location: PostgresLocation,
) -> PostgresDatabase:
    """Return this process's one database for a PostgreSQL location.

    Every repository over the same URL shares its connection, which is opened
    when it is first used.

    Raises:
        DatabaseUnavailableError: The `postgres` extra is not installed.
    """

    database = _POSTGRES_DATABASES.get(location)

    if database is None:
        database = PostgresDatabase(location)
        _POSTGRES_DATABASES[location] = database

    return database


def close_postgres_databases() -> None:
    """Close every PostgreSQL connection this process opened."""

    for database in _POSTGRES_DATABASES.values():
        database.close()

    _POSTGRES_DATABASES.clear()


def open_repositories(
    location: DatabaseLocation | str | Path,
    *,
    content: Callable[[], ContentStore] | None = None,
) -> Repositories:
    """Return every repository of the database one location names.

    Nothing is opened until a repository is first used. `content` makes a
    content store kept outside the database, the first time it is used.

    Raises:
        DatabaseUnavailableError: It is a PostgreSQL database, and the
            `postgres` extra is not installed.
    """

    resolved = (
        location
        if isinstance(location, SQLiteLocation | PostgresLocation)
        else parse_database_location(location)
    )

    if isinstance(resolved, PostgresLocation):
        return Repositories(resolved, postgres_database(resolved), content=content)

    return Repositories(resolved, SQLiteDatabase(resolved.path), content=content)


__all__ = [
    "SCHEMA_TABLES",
    "Repositories",
    "close_postgres_databases",
    "open_repositories",
    "postgres_database",
]
