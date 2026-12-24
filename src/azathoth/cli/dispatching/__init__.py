"""Command dispatch for the Azathoth CLI."""

from azathoth.cli.dispatching.agents import dispatch_agent_command
from azathoth.cli.dispatching.benchmark_authoring import dispatch_benchmark_authoring_command
from azathoth.cli.dispatching.benchmarks import (
    dispatch_benchmark_command,
)
from azathoth.cli.dispatching.budgets import dispatch_budget_command
from azathoth.cli.dispatching.context import dispatch_context_command
from azathoth.cli.dispatching.experiments import dispatch_experiment_command
from azathoth.cli.dispatching.goals import dispatch_goal_command
from azathoth.cli.dispatching.invocations import dispatch_invocation_command
from azathoth.cli.dispatching.jobs import dispatch_job_command
from azathoth.cli.dispatching.judges import dispatch_judge_command
from azathoth.cli.dispatching.models import dispatch_model_command
from azathoth.cli.dispatching.remote import dispatch_remote_command
from azathoth.cli.dispatching.revision_diffs import dispatch_diff_command
from azathoth.cli.dispatching.runs import dispatch_run_command
from azathoth.cli.dispatching.spend import dispatch_spend_command
from azathoth.cli.dispatching.tools import dispatch_tool_command
from azathoth.cli.dispatching.wiki import dispatch_wiki_command
from azathoth.cli.dispatching.worker import dispatch_worker_command
from azathoth.cli.dispatching.workflows import dispatch_workflow_command

__all__ = [
    "dispatch_agent_command",
    "dispatch_benchmark_authoring_command",
    "dispatch_benchmark_command",
    "dispatch_budget_command",
    "dispatch_context_command",
    "dispatch_wiki_command",
    "dispatch_diff_command",
    "dispatch_experiment_command",
    "dispatch_goal_command",
    "dispatch_invocation_command",
    "dispatch_job_command",
    "dispatch_judge_command",
    "dispatch_model_command",
    "dispatch_remote_command",
    "dispatch_run_command",
    "dispatch_spend_command",
    "dispatch_tool_command",
    "dispatch_worker_command",
    "dispatch_workflow_command",
]
