from __future__ import annotations

from ag_ui.core import ActivityMessage, UserMessage
from pydantic_ai.messages import ModelRequest
from pydantic_ai.ui.ag_ui._utils import UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agent_session import _ClientFilesAdapter
from django_ag_ui.agent.types.client_prompt import ClientPrompt


def test_an_uploaded_file_is_recorded_without_an_id_beside_the_prompt_it_came_with() -> None:
    content = {"file_id": "f1", "provider_name": "openai"}
    kind = UPLOADED_FILE_ACTIVITY_TYPE
    file = ActivityMessage(id="a1", role="activity", activity_type=kind, content=content)

    (loaded,) = _ClientFilesAdapter.load_messages(
        [file, UserMessage(id="p1", content="read it")], preserve_file_data=True
    )

    assert isinstance(loaded, ModelRequest)
    assert [held["id"] for held in (loaded.metadata or {})[ClientPrompt.KEY]] == ["", "p1"]
