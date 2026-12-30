from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.core.management import call_command
from django_spec_agents.contrib.store.types.stripped_file_activity_type import (
    STRIPPED_FILE_ACTIVITY_TYPE,
)
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from tests.agent.replay.killed_worker import KilledWorker
from tests.agent.test_agui_view import _drain, _post
from tests.agent.test_files_a_model_makes import _DrawingModel
from tests.agent.test_resumed_history_through_the_view import _assert_no_id_twice, _body, _user
from tests.stored_messages import without_saved_run

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.mark.parametrize(
    ("cleaned_after", "logs"),
    [(None, True), (None, False), ("r1", True), ("r2", True), ("r2", False)],
)
async def test_a_killed_run_keeps_the_file_it_made_and_a_cleaned_one_stays_cleaned(
    cleaned_after: str | None, logs: bool
) -> None:
    worker = KilledWorker()
    server = AGUIServer(
        ToolRegistry(),
        model=_DrawingModel("drawn"),
        csrf_exempt=True,
        conversation_store=worker.conversations,
        step_store=worker.steps,
        run_store=worker.runs if logs else None,
        config=build_ag_ui_config(heartbeat_seconds=0, preserve_file_data=True),
    )
    routes = {p.name: p.callback for p in server.urls[0]}

    async def turn(run: str, prompt: str, source: str | None = None) -> list[dict[str, Any]]:
        request = _post(_body([_user(f"u-{run}", prompt)], run_id=run))
        resumed = {"resume_from": source} if source else {}
        response = await routes["resume" if source else "endpoint"](request, **resumed)
        assert "RUN_ERROR" not in await _drain(response)
        if run == cleaned_after:
            clean = sync_to_async(call_command)
            await clean("agent_store_strip_inline_bytes", include_preserved=True, verbosity=0)
        row = await worker.conversations.load("t1", request=request)
        return list(row.messages)

    await turn("r1", "draw")
    worker.killed = True
    await turn("r2", "bluer", "r1")
    worker.killed = False

    row = await turn("r3", "redder", "r2")

    first = STRIPPED_FILE_ACTIVITY_TYPE if cleaned_after else FILE_ACTIVITY_TYPE
    shown = [m.get("activityType") or m["content"] for m in without_saved_run(row)]
    assert shown == [
        *("draw", first, "drawn"),
        *("bluer", FILE_ACTIVITY_TYPE, "drawn"),
        *("redder", FILE_ACTIVITY_TYPE, "drawn"),
    ]
    _assert_no_id_twice(row)
