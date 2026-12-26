from __future__ import annotations

from ag_ui.core import ActivityMessage, UserMessage
from pydantic_ai.messages import ModelRequest
from pydantic_ai.ui.ag_ui._utils import UPLOADED_FILE_ACTIVITY_TYPE

from django_ag_ui.agent.agent_session import _ClientFilesAdapter
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.sent_prompt import SentPrompt
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from django_ag_ui.agent.with_sent_prompts import with_sent_prompts


def _prompt(name: str, text: str) -> UserMessage:
    return UserMessage(id=name, role="user", content=text)


def _marked(name: str, text: str) -> UserMessage:
    mark = SentPrompt(ClientPrompt("", "", []))
    message = _prompt(name, text)
    return message.model_copy(update={"metadata": {SentPrompt.KEY: mark}})


def _ids(message: ModelRequest) -> list[str]:
    return [held["id"] for held in (message.metadata or {})[ClientPrompt.KEY]]


def test_an_uploaded_file_is_recorded_without_an_id_beside_the_prompt_it_came_with() -> None:
    content = {"file_id": "f1", "provider_name": "openai"}
    kind = UPLOADED_FILE_ACTIVITY_TYPE
    file = ActivityMessage(id="a1", role="activity", activity_type=kind, content=content)

    (loaded,) = _ClientFilesAdapter.load_messages(
        [file, _prompt("p1", "read it")], preserve_file_data=True
    )

    assert isinstance(loaded, ModelRequest)
    assert _ids(loaded) == ["", "p1"]


def test_a_prompt_sent_again_leaves_the_one_with_a_blank_id_ahead_of_it() -> None:
    history = _ClientFilesAdapter.load_messages([_prompt("", "blank"), _prompt("p2", "two")])

    (kept,) = with_prompts_ahead(history, [_prompt("p2", "two edited")])

    assert _ids(kept) == [""]
    assert [part.content for part in kept.parts] == ["blank"]


def test_two_prompts_with_a_blank_id_are_not_taken_for_one() -> None:
    dumped = [_marked("d1", "one"), _marked("d2", "two")]

    kept = with_sent_prompts(dumped, posted=set())

    assert [(message.id, message.content) for message in kept] == [("d1", "one"), ("d2", "two")]
