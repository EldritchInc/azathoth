"""Tests that the spend ledger names the agent a step's tree acts for (ADR 0175).

A step's call whose tree acts for an agent names it, written by the meter
from the step's lineage, and the ledger reads the calls of one agent's
trees alone. A call made outside any step names no agent.
"""

import asyncio
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from azathoth.budgets import InMemoryModelSpendRepository, ModelSpendRepository, SpendMeter
from azathoth.context import running_step
from azathoth.providers import Prompt
from tests.budgets.test_metering import STEP, Priced, Ticking
from tests.budgets.test_model_spend import OUTSIDE_A_STEP, ledger, spent

__all__ = ["ledger"]

AGENT = UUID("c1750000-0000-4000-8000-000000000301")

OTHER_AGENT = UUID("c1750000-0000-4000-8000-000000000302")


def test_a_steps_call_is_kept_with_its_agent(
    ledger: ModelSpendRepository,
) -> None:
    call = spent(1, agent_id=AGENT)

    ledger.record(call)

    assert ledger.calls() == (call,)
    assert ledger.calls()[0].agent_id == AGENT


def test_the_calls_of_one_agents_trees_are_read_alone(
    ledger: ModelSpendRepository,
) -> None:
    ledger.record(spent(1, agent_id=AGENT))
    ledger.record(spent(2, minutes=1, agent_id=OTHER_AGENT))
    ledger.record(spent(3, minutes=2))
    ledger.record(spent(4, minutes=3, **OUTSIDE_A_STEP))
    ledger.record(spent(5, minutes=4, agent_id=AGENT))

    assert [call.id for call in ledger.calls(agent_id=AGENT)] == [UUID(int=1), UUID(int=5)]
    assert [call.id for call in ledger.calls(agent_id=OTHER_AGENT)] == [UUID(int=2)]
    assert len(ledger.calls()) == 5


def test_only_a_steps_call_names_an_agent() -> None:
    outside: dict[str, Any] = {**OUTSIDE_A_STEP, "agent_id": AGENT}

    with pytest.raises(ValidationError, match="Only a step's call names the agent"):
        spent(1, **outside)


def test_the_meter_writes_the_agent_a_steps_tree_acts_for() -> None:
    ledger = InMemoryModelSpendRepository()
    meter = SpendMeter(ledger, clock=Ticking())

    with running_step(STEP.model_copy(update={"agent_id": AGENT})):
        asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="Hi.")))

    with running_step(STEP):
        asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="Hi.")))

    asyncio.run(meter.completion("openrouter/acme/small", Priced(), Prompt(text="Hi.")))

    assert [call.agent_id for call in ledger.calls()] == [AGENT, None, None]
