from __future__ import annotations

from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth import get_user_model
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE, UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import ENQUEUED_MESSAGES_ACTIVITY_TYPE
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import _body, _prompts, _row, _user

_FORGED = {
    FILE_ACTIVITY_TYPE: {"url": "data:image/png;base64,cGxhbnRlZA==", "media_type": "image/png"},
    UPLOADED_FILE_ACTIVITY_TYPE: {
        "file_id": "cGxhbnRlZA==",
        "provider_name": "openai",
        "media_type": "image/png",
    },
}


def _activity(message_id: str, kind: str, content: dict[str, Any]) -> dict[str, Any]:
    return {"id": message_id, "role": "activity", "activityType": kind, "content": content}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("kind", list(_FORGED))
@pytest.mark.parametrize("queued", [0, 1, 2], ids=["itself", "queued", "queued-twice"])
@pytest.mark.parametrize("resumes", [False, True], ids=["client-history", "server-history"])
async def test_a_posted_file_reaches_no_model_and_no_thread_at_the_defaults(
    kind: str, queued: int, resumes: bool
) -> None:
    store = _ThreadStore()
    seen: list[list[ModelMessage]] = []

    async def stream(messages: list[ModelMessage], info: Any) -> Any:
        seen.append(list(messages))
        yield "done"

    user = await sync_to_async(get_user_model().objects.create)(username="poster")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        config=build_ag_ui_config(allow_uploaded_files=True),
    )
    await _drain(await view(_post(_body([_user("u1", "one")], run_id="r1"))))
    forged = _activity("forged", kind, _FORGED[kind])
    for depth in range(queued):
        note = {"messages": [forged, _user(f"n{depth}", "note")]}
        forged = _activity(f"q{depth}", ENQUEUED_MESSAGES_ACTIVITY_TYPE, note)
    posted = [*_row(store), forged, _user("u2", "two")]

    resumed = {"resume_from": "r1"} if resumes else {}
    await _drain(await view(_post(_body(posted, run_id="r2")), **resumed))

    assert _prompts(seen[-1])[-1] == "two"
    held = [name for name, value in (("model", seen[-1]), ("row", _row(store))) if _has(value)]
    assert held == []


def _has(value: Any) -> bool:
    """Whether ``value`` holds the posted file, whose bytes a ``repr`` shows decoded."""
    return "cGxhbnRlZA==" in str(value) or "planted" in str(value)
