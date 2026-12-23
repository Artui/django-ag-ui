from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents import DetachedFileNotes
from pydantic_ai import Agent

from django_ag_ui import ToolRegistry
from tests.agent.test_a_file_an_earlier_run_read import _GONE, _NEXT, _Mount, _notes, _read

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize("composed", [True, False])
async def test_an_agent_factory_adds_the_capability_itself(composed: bool) -> None:
    def factory(registry: ToolRegistry, config: Any) -> Agent[Any, Any]:
        return Agent(mount.model(), capabilities=[DetachedFileNotes()] if composed else [])

    mount = _Mount("read_attachment", agent_factory=factory, model=None)
    held = await mount.first_run("posted")

    await mount.post("r2", [*held, _NEXT])

    expected = _GONE["read_attachment"] if composed else _notes(held)[0]
    assert _read(mount.seen[-1]) == (0, expected)
