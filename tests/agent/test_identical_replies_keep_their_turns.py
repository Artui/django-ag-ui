from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_view import DjangoAGUIView
from tests.agent.test_agui_view import _drain, _post, _registry, _ThreadStore
from tests.agent.test_resumed_history_through_the_view import (
    _body,
    _contents,
    _row,
    _user,
    _user_named,
    _view,
)


def _answering(*answers: str) -> FunctionModel:
    left = list(answers)

    async def stream(messages: Any, info: Any) -> Any:
        yield left.pop(0)

    return FunctionModel(stream_function=stream)


async def _turn(view: Any, name: str, run: str, *, source: str | None, thread: str = "t1") -> str:
    body = _body([_user(f"u-{run}", name)], run_id=run, thread_id=thread)
    options = {} if source is None else {"resume_from": source}
    return await _drain(await view(_post(body), **options))


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("answers", [("a", "b", "c", "d", "e"), ("a", "same", "c", "same", "e")])
async def test_resuming_past_a_branch_keeps_every_turn_of_the_resumed_run(answers: Any) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("brancher"), store, _answering(*answers))
    await _turn(view, "one", "r1", source=None)
    await _turn(view, "two", "r2", source="r1")
    await _turn(view, "three", "r3", source="r2")
    await _turn(view, "branch", "r4", source="r1")
    await _turn(view, "four", "r5", source="r3")

    assert [p for p in _contents(_row(store), "user") if p != "branch"] == [
        "one",
        "two",
        "three",
        "four",
    ]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("answers", [("a", "b", "c", "d"), ("a", "same", "same", "d")])
async def test_a_fork_into_a_new_thread_holds_the_forked_runs_own_prompts(answers: Any) -> None:
    store = _ThreadStore()
    view = _view(await _user_named("two-tabs"), store, _answering(*answers))
    await _turn(view, "one", "r1", source=None)
    seen = [dict(m) for m in _row(store)]
    for run, prompt in (("r2", "first tab"), ("r3", "second tab")):
        sent = [*seen, _user(f"u-{run}", prompt)]
        await _drain(await view(_post(_body(sent, run_id=run))))
    await _turn(view, "next", "r4", source="r2", thread="t2")

    assert _contents(_row(store, "t2"), "user") == ["one", "first tab", "next"]


class _FoldsHistoryIntoAPrompt(AbstractCapability[Any]):
    async def before_model_request(self, ctx: Any, request_context: Any) -> Any:
        if len(request_context.messages) > 3:
            folded = [ModelRequest(parts=[UserPromptPart("All of it so far, in short.")])]
            request_context.messages = folded
            ctx.messages[:] = folded
        return request_context


@pytest.mark.django_db(transaction=True)
async def test_a_host_that_folds_history_into_a_prompt_keeps_the_stored_thread() -> None:
    store = _ThreadStore()
    user = await _user_named("folder")
    view = DjangoAGUIView(
        _registry(),
        model=_answering("a", "b", "c", "d"),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        capabilities=[_FoldsHistoryIntoAPrompt()],
    )
    for run, prompt in enumerate(("one", "two", "three", "four")):
        await _turn(view, prompt, f"r{run}", source=f"r{run - 1}" if run else None)

    assert _contents(_row(store), "user") == ["one", "two", "three", "four"]
    assert _contents(_row(store), "assistant") == ["a", "b", "c", "d"]


@pytest.mark.django_db(transaction=True)
async def test_a_client_that_renames_its_messages_keeps_the_image_it_sent() -> None:
    store = _ThreadStore()
    view = _view(await _user_named("sender"), store, _answering("a", "b", "c"))
    source = {"type": "data", "value": "aGk=", "mimeType": "image/png"}
    said = [{"type": "text", "text": "what is this"}, {"type": "image", "source": source}]
    sent = [{"id": "u-r1", "role": "user", "content": said}]
    await _drain(await view(_post(_body(sent, run_id="r1"))))
    renamed = [{**message, "id": f"{message['id']}-again"} for message in _row(store)]
    await _drain(await view(_post(_body([*renamed, _user("u-r2", "next")], run_id="r2"))))
    await _turn(view, "more", "r3", source="r1")

    assert [part["type"] for part in _row(store)[0]["content"]] == ["text", "image"]


@pytest.mark.django_db(transaction=True)
async def test_an_image_sent_after_a_steered_turn_stays_in_the_thread() -> None:
    async def stream(messages: Any, info: Any) -> Any:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="note", json_args="{}", tool_call_id="c1")}
        else:
            yield f"answer {len(messages)}"

    toolset = FunctionToolset()

    @toolset.tool
    def note(ctx: RunContext[Any]) -> str:
        ctx.enqueue("and be quick")
        return "noted"

    store, user = _ThreadStore(), await _user_named("steered")
    view = DjangoAGUIView(
        _registry(),
        model=FunctionModel(stream_function=stream),
        step_store=DefaultStepStore,
        conversation_store=store,
        get_user=lambda _request: user,
        toolsets=[toolset],
    )
    await _turn(view, "one", "r1", source=None)
    source = {"type": "data", "value": "aGk=", "mimeType": "image/png"}
    image = {"id": "u-r2", "role": "user", "content": [{"type": "image", "source": source}]}
    await _drain(await view(_post(_body([*_row(store), image], run_id="r2"))))
    await _turn(view, "three", "r3", source="r2")

    assert [m["id"] for m in _row(store) if m["role"] == "user"] == ["u-r1", "u-r2", "u-r3"]
