"""The contract every model call keeps, on which budgets are built.

Azathoth asks a model in five places: a prompt step, a decision step, a
semantic judge, an embedding, and `ModelExecutor`. Each returns what its
call cost as the reply said: billed, estimated, or unknown, never free.
Each asks the model it is given; a runtime that keeps spend gives them
metered models, so the calls that reach a provider are its `SpendMeter`'s,
which writes each to the spend ledger as it is answered (ADR 0164).

A step's call is asked while that step is current, so whatever is asked
knows the step, its attempt, its run, and the root run of its tree. A child
run's steps name the root of the run that started them, whether the child
runs in its parent's process or in its own. A judge's call and an embedding
are asked outside any step: they are the instance's spending, not a run's.

Budgets meter each of these calls where it is asked. A call site added
anywhere else must be named here, or this contract fails.
"""

import ast
import asyncio
from pathlib import Path
from uuid import UUID

from azathoth.context import (
    Context,
    LineageRun,
    LineageStep,
    StepLineage,
    active_step_lineage,
    child_lineage,
    create_lineage_event,
    decode_step_lineage,
    encode_step_lineage,
)
from azathoth.evaluation import (
    ExpectedOutcome,
    JudgeEntry,
    JudgeRotation,
    OutcomeComparison,
    SemanticEvaluator,
)
from azathoth.prompting import ContextDecisionStrategy, ContextPromptStrategy, PromptTemplate
from azathoth.providers import (
    ChoiceAnswer,
    ChoiceQuestion,
    DecisionChoice,
    DecisionRequest,
    DecisionResponse,
    ModelExecutor,
    ModelRequest,
    ModelResponse,
    Prompt,
)
from azathoth.strategies import StrategyExecutionMetrics, StrategyMetadata
from azathoth.workflows import WorkflowRun, WorkflowRunner
from tests.workflows.test_spend_ledger import workflow

SOURCE = Path(__file__).parents[2] / "src"

ASKING = frozenset({"complete", "decide", "embed"})

MODEL_CALLS = {
    ("azathoth/api/catalog.py", "Models.embed", "embed", "embedder"),
    ("azathoth/budgets/metering.py", "SpendMeter.completion", "complete", "model"),
    ("azathoth/budgets/metering.py", "SpendMeter.decision", "decide", "model"),
    ("azathoth/budgets/metering.py", "SpendMeter.embedding", "embed", "model"),
    (
        "azathoth/evaluation/semantic.py",
        "SemanticEvaluator.evaluate",
        "complete",
        "self._models[judge.identifier]",
    ),
    (
        "azathoth/prompting/decision_strategy.py",
        "ContextDecisionStrategy.run",
        "decide",
        "self._decision_model",
    ),
    ("azathoth/prompting/execution.py", "execute_prompt_response", "complete", "language_model"),
    ("azathoth/providers/execution.py", "ModelExecutor.execute", "complete", "language_model"),
}
"""Every call that asks a model: where it is, what it asks, and of what."""

NOT_MODEL_CALLS = {
    ("azathoth/api/wiki.py", "_ModelEmbedder.embed", "embed", "self.models"),
    ("azathoth/cli/embeddings.py", "embed_texts", "embed", "instance.models"),
    ("azathoth/remote/listings.py", "visible", "decide", "policy"),
    (
        "azathoth/remote/server.py",
        "RemoteServer._decide.first_refusal",
        "decide",
        "self.seams.policy",
    ),
    ("azathoth/remote/service.py", "action_permissions", "decide", "policy"),
    ("azathoth/wiki/embeddings.py", "embedded", "embed", "embedder"),
}
"""Calls by the same names that ask no model themselves: the API's own embed, the wiki's
recall reaching it, and policies."""

WORKFLOW_ID = UUID("c1640000-0000-4000-8000-000000000001")

STEP_ID = UUID("c1640000-0000-4000-8000-000000000002")

ROOT = LineageRun(
    workflow_id=UUID("c1640000-0000-4000-8000-000000000003"),
    run_id=UUID("c1640000-0000-4000-8000-000000000004"),
)

PARENT = LineageStep(
    workflow_id=ROOT.workflow_id,
    run_id=ROOT.run_id,
    step_id=UUID("c1640000-0000-4000-8000-000000000005"),
    attempt=2,
)


class Calls(ast.NodeVisitor):
    """Find the calls in one module of a method named as a model is asked."""

    def __init__(
        self,
        module: str,
    ) -> None:
        self._module = module
        self._scope: list[str] = []
        self.found: set[tuple[str, str, str, str]] = set()

    def visit_scope(
        self,
        node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef,
    ) -> None:
        """Visit a function's or a class's body under its name."""

        self._scope.append(node.name)
        self.generic_visit(node)
        self._scope.pop()

    visit_FunctionDef = visit_scope
    visit_AsyncFunctionDef = visit_scope
    visit_ClassDef = visit_scope

    def visit_Call(
        self,
        node: ast.Call,
    ) -> None:
        """Keep a call by one of the names, with where it is and what it is called on."""

        if isinstance(node.func, ast.Attribute) and node.func.attr in ASKING:
            self.found.add(
                (
                    self._module,
                    ".".join(self._scope),
                    node.func.attr,
                    ast.unparse(node.func.value),
                )
            )

        self.generic_visit(node)


def calls_by_name() -> set[tuple[str, str, str, str]]:
    """Return every call in Azathoth's source of a method named as a model is asked."""

    found: set[tuple[str, str, str, str]] = set()

    for path in sorted(SOURCE.rglob("*.py")):
        calls = Calls(path.relative_to(SOURCE).as_posix())
        calls.visit(ast.parse(path.read_text(encoding="utf-8")))
        found |= calls.found

    return found


class Replying:
    """A model that replies at a cost, keeping the step current at each call."""

    def __init__(
        self,
        cost: float | None = 0.003,
    ) -> None:
        self._cost = cost
        self.steps: list[StepLineage | None] = []

    def response(
        self,
        text: str,
    ) -> ModelResponse:
        """Return its reply."""

        return ModelResponse(
            text=text,
            provider="xai",
            model="grok-5",
            prompt_tokens=900,
            completion_tokens=100,
            total_tokens=1_000,
            latency_ms=30,
            estimated_cost_usd=self._cost,
            cost_basis=None if self._cost is None else "estimated",
        )

    async def complete(
        self,
        prompt: Prompt,
    ) -> ModelResponse:
        """Reply, keeping the step current."""

        del prompt
        self.steps.append(active_step_lineage())

        return self.response('{"verdict": "pass", "reason": "They agree."}')


class Deciding:
    """A decision model that answers at a cost, keeping the step current at each call."""

    def __init__(self) -> None:
        self.steps: list[StepLineage | None] = []

    async def decide(
        self,
        request: DecisionRequest,
    ) -> DecisionResponse:
        """Answer the first choice, keeping the step current."""

        self.steps.append(active_step_lineage())

        del request

        return DecisionResponse(
            answers=(ChoiceAnswer(name="queue", choice="billing", confidence=1.0),),
            provider="ai-gateway",
            model="typesafe-ai/jev",
            prompt_tokens=40,
            completion_tokens=2,
            total_tokens=42,
            latency_ms=12,
            estimated_cost_usd=0.0004,
            cost_basis="billed",
        )


def metadata() -> StrategyMetadata:
    """Return a step's strategy metadata."""

    return StrategyMetadata(
        id=UUID("c1640000-0000-4000-8000-000000000006"),
        name="ask",
        description="Ask.",
        version="1.0.0",
    )


def prompt_step(
    model: Replying,
) -> ContextPromptStrategy:
    """Return a prompt step asking a model."""

    return ContextPromptStrategy(
        metadata=metadata(),
        template=PromptTemplate(text="Answer."),
        language_model=model,
    )


def decision_step(
    model: Deciding,
) -> ContextDecisionStrategy:
    """Return a decision step asking one question of a decision model."""

    return ContextDecisionStrategy(
        metadata=metadata(),
        template=PromptTemplate(text="Route this."),
        questions=(
            ChoiceQuestion(
                name="queue",
                instructions="Which queue?",
                choices=(DecisionChoice(value="billing"), DecisionChoice(value="shipping")),
            ),
        ),
        decision_model=model,
    )


def run(
    step: ContextPromptStrategy | ContextDecisionStrategy,
    context: Context | None = None,
) -> WorkflowRun:
    """Run a one-step workflow, as a root run or as the child the context names."""

    return asyncio.run(
        WorkflowRunner().run_recording_failures(
            workflow(WORKFLOW_ID, STEP_ID, step, "asking"),
            context if context is not None else Context(),
        )
    )


def as_child(
    step: StepLineage,
) -> Context:
    """Return the initial context of a child run a step started."""

    return Context(events=(create_lineage_event(child_lineage(step, workflow_id=WORKFLOW_ID)),))


def metrics_of(
    ran: WorkflowRun,
) -> StrategyExecutionMetrics:
    """Return what a one-step run's call recorded."""

    execution = ran.steps[0].execution

    assert execution is not None
    assert execution.metrics is not None

    return execution.metrics


# Where Azathoth asks a model


def test_these_are_the_only_places_azathoth_asks_a_model() -> None:
    assert calls_by_name() == MODEL_CALLS | NOT_MODEL_CALLS


# What each call says it cost


def test_a_decision_step_records_its_answers_model_tokens_and_cost() -> None:
    metrics = metrics_of(run(decision_step(Deciding())))

    assert (
        metrics.provider,
        metrics.model,
        metrics.prompt_tokens,
        metrics.completion_tokens,
        metrics.estimated_cost_usd,
        metrics.cost_basis,
    ) == ("ai-gateway", "typesafe-ai/jev", 40, 2, 0.0004, "billed")


def test_the_model_executor_returns_the_models_reply_as_it_came() -> None:
    model = Replying(None)

    reply = asyncio.run(ModelExecutor().execute(ModelRequest(prompt=Prompt(text="Hi.")), model))

    assert reply == model.response('{"verdict": "pass", "reason": "They agree."}')
    assert reply.estimated_cost_usd is None
    assert model.steps == [None]


# Whose call it is


def test_a_root_runs_step_is_current_while_its_model_is_asked() -> None:
    model = Replying()
    ran = run(prompt_step(model))

    (step,) = model.steps

    assert step is not None
    assert (step.step.run_id, step.step.step_id, step.step.attempt) == (ran.id, STEP_ID, 1)
    assert (step.depth, step.root.run_id, step.root.workflow_id) == (0, ran.id, WORKFLOW_ID)


def test_a_decision_steps_model_is_asked_while_its_step_is_current() -> None:
    model = Deciding()
    ran = run(decision_step(model))

    (step,) = model.steps

    assert step is not None
    assert (step.step.run_id, step.root.run_id) == (ran.id, ran.id)


def test_a_childs_steps_name_the_root_of_the_run_that_started_it() -> None:
    model = Replying()
    parent = StepLineage(step=PARENT, depth=0, root=ROOT)
    ran = run(prompt_step(model), as_child(parent))

    (step,) = model.steps

    assert step is not None
    assert step.step.run_id == ran.id
    assert (step.depth, step.root) == (1, ROOT)


def test_a_child_in_its_own_process_names_the_same_root() -> None:
    model = Replying()
    crossed = decode_step_lineage(encode_step_lineage(StepLineage(step=PARENT, depth=0, root=ROOT)))

    run(prompt_step(model), as_child(crossed))

    (step,) = model.steps

    assert step is not None
    assert (step.depth, step.root) == (1, ROOT)


def test_a_judge_is_asked_outside_any_step() -> None:
    judge = JudgeEntry(provider="xai", model="grok-5")
    model = Replying()
    evaluator = SemanticEvaluator(
        rotation=JudgeRotation(entries=(judge,)),
        models={judge.identifier: model},
    )

    result = asyncio.run(
        evaluator.evaluate(
            ExpectedOutcome(
                description="It agrees.", value="yes", comparison=OutcomeComparison.SEMANTIC
            ),
            "yes",
        )
    )

    assert model.steps == [None]
    assert result.score == 1.0
