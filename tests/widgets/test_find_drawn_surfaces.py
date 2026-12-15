from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from pydantic_ai.messages import ModelRequest, ToolReturnPart

from django_ag_ui.agent.a2ui_activity import a2ui_activity
from django_ag_ui.widgets.find_drawn_surfaces import find_drawn_surfaces


def _return(call_id: str) -> ToolReturnPart:
    surface = {"surfaceId": "orders", "catalogId": "cat", "components": []}
    painted = a2ui_activity(
        [{"version": "1.0", "createSurface": surface}], message_id=f"a2ui-surface-{call_id}"
    )
    return ToolReturnPart("render_a2ui", "Rendered", call_id, metadata=[painted])


class _Store:
    """Runs oldest first, each with the calls it made and the messages its snapshot holds."""

    def __init__(self, runs: dict[str, tuple[list[str], list[Any]]]) -> None:
        self._runs = runs

    async def list_runs(self, *, conversation_id: str) -> list[Any]:
        return [SimpleNamespace(run_id=run_id) for run_id in self._runs]

    async def list_events(self, *, run_id: str) -> list[Any]:
        return [SimpleNamespace(tool_call_id=call) for call in self._runs[run_id][0]]

    async def latest_snapshot(self, *, run_id: str, include_interrupted: bool) -> Any:
        return SimpleNamespace(messages=self._runs[run_id][1])


async def test_a_resumed_runs_snapshot_does_not_answer_for_a_call_an_earlier_run_made() -> None:
    first = [ModelRequest([_return("c1")])]
    resumed = [ModelRequest([_return("c1"), _return("c2")])]
    store = _Store({"r1": (["c1"], first), "r2": (["c2"], resumed)})

    found = await find_drawn_surfaces(store, "t1", ["c1", "c2"])

    assert found["c1"].messages is first
    assert found["c2"].messages is resumed
