from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.messages import CompactionPart, LoadCapabilityReturnPart, ModelMessage
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from django_ag_ui import CompactionObserver
from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _activity_snapshots, _user_named
from tests.guides.test_guides_through_the_view import _AGENDA, _WEEK, _body, _offered, _Seen


def _parts(messages: list[ModelMessage], kind: type[Any]) -> list[Any]:
    return [part for message in messages for part in message.parts if isinstance(part, kind)]


@pytest.mark.django_db(transaction=True)
async def test_a_loaded_guide_reaches_the_model_after_a_sliding_window_compaction() -> None:
    load = DeltaToolCall(name="load_capability", json_args=json.dumps({"id": "agenda-tips"}))
    double = DeltaToolCall(name="double", json_args='{"n": 2}')
    seen = _Seen(load, double, double, double)
    user = await _user_named("guided")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=seen),
        step_store=DefaultStepStore,
        conversation_store=_ThreadStore(),
        get_user=lambda _request: user,
        guides=[_WEEK, _AGENDA],
        capabilities=[
            CompactionThreshold(tokens=1),
            CompactionObserver(SlidingWindowCompaction(keep_messages=2)),
        ],
    )
    body = await _drain(await view(_post(_body("agenda"))))
    assert any(s["activityType"] == "compaction" for s in _activity_snapshots(body))
    # The window dropped the load the model made, and the same run still has the guide.
    assert _parts(seen.messages[-1], LoadCapabilityReturnPart) == []
    assert "Group by day." in str(seen.messages[-1])

    follow_up = [{"id": "u2", "role": "user", "content": "And now?"}]
    resumed = _post(_body("week", messages=follow_up, run_id="r2"))
    await _drain(await view(resumed, resume_from="r1"))
    assert [part.kind for part in _parts(seen.messages[-1], CompactionPart)] == ["truncation"]
    assert _offered(seen.infos[-1].instructions or "", _AGENDA)
    assert "Group by day." in str(seen.messages[-1])
    assert "withdrawn" not in str(seen.messages[-1])
