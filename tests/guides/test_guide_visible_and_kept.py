from __future__ import annotations

import json
import logging
from typing import Any

import pytest
from ag_ui.core import RunAgentInput
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.guides import Guide, WithheldReason
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import (
    LoadCapabilityCallPart,
    LoadCapabilityReturnPart,
    ModelRequest,
    ModelResponse,
    UserPromptPart,
)
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.django_agui_view import DjangoAGUIView, _log_selection
from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from tests.agent.test_queued_browser_start import _body as queued_body
from tests.agent.test_queued_browser_start import _Model as queued_model
from tests.agent.test_queued_browser_start import _post as queued_post
from tests.agent.test_queued_browser_start import _route as queued_route
from tests.agent.test_queued_browser_start import _server as queued_server
from tests.agent.worker_queue import WorkerQueue
from tests.authed_request_factory import AuthedAsyncRequestFactory, AuthedRequestFactory
from tests.guides.test_guides_through_the_view import (
    _AGENDA,
    _DRAG,
    _WEEK,
    _body,
    _offered,
    _run,
    _Seen,
    _server,
)

_TIPS = Guide("tips", "General tips.", "Answer in one line.")


def _load(name: str) -> DeltaToolCall:
    return DeltaToolCall(name="load_capability", json_args=json.dumps({"id": name}))


def _events(stream: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.removeprefix("data: "))
        for line in stream.splitlines()
        if line.startswith("data: ")
    ]


def _resent(stream: str, follow_up: str) -> list[dict[str, Any]]:
    """The history a client re-sends after ``stream``, rebuilt from its own events."""
    messages: list[dict[str, Any]] = [{"id": "u1", "role": "user", "content": "Move it."}]
    for event in _events(stream):
        if event["type"] == "TOOL_CALL_START":
            call = {"id": event["toolCallId"], "type": "function"}
            call["function"] = {"name": event["toolCallName"], "arguments": ""}
            messages.append({"id": event["parentMessageId"], "role": "assistant"})
            messages[-1]["toolCalls"] = [call]
        elif event["type"] == "TOOL_CALL_ARGS":
            messages[-1]["toolCalls"][0]["function"]["arguments"] += event["delta"]
        elif event["type"] == "TOOL_CALL_RESULT":
            messages.append(
                {
                    "id": event["messageId"],
                    "role": "tool",
                    "toolCallId": event["toolCallId"],
                    "content": event["content"],
                }
            )
    messages.append({"id": "u2", "role": "user", "content": follow_up})
    return messages


@pytest.mark.django_db(transaction=True)
async def test_guide_visible_may_read_the_database_and_runs_once_per_guide() -> None:
    calls: list[str] = []

    def visible(request: HttpRequest, guide: Guide) -> bool:
        calls.append(guide.name)
        return get_user_model().objects.filter(username=guide.name).exists()

    await get_user_model().objects.acreate(username="tips")
    seen = _Seen()
    await _run(_server(seen, _AGENDA, _TIPS, guide_visible=visible), _body("agenda"))
    assert _offered(seen.instructions, _TIPS)
    assert not _offered(seen.instructions, _AGENDA)
    assert calls == ["agenda-tips", "tips"]


async def test_a_hidden_guide_is_withheld_as_not_visible_on_the_session() -> None:
    server = _server(_Seen(), _AGENDA, _DRAG, _TIPS)
    request = AuthedRequestFactory().post("/agent/")
    run_input = RunAgentInput.model_validate_json(_body("week"))
    session = server._view._session(request, run_input, hidden_guides=frozenset({"tips"}))
    withheld = {w.guide.name: w.reason for w in session.guide_selection.withheld}
    assert withheld == {
        "agenda-tips": WithheldReason.ROUTE,
        "drag-help": WithheldReason.MISSING_TOOLS,
        "tips": WithheldReason.NOT_VISIBLE,
    }


async def test_a_session_with_no_guides_has_no_selection() -> None:
    server = _server(_Seen())
    run_input = RunAgentInput.model_validate_json(_body("week"))
    session = server._view._session(AuthedRequestFactory().post("/agent/"), run_input)
    assert session.guide_selection is None


async def test_the_selection_is_logged_by_name_without_guide_text(
    caplog: pytest.LogCaptureFixture,
) -> None:
    server = _server(
        _Seen(), _WEEK, _DRAG, _TIPS, guide_visible=lambda _r, guide: guide is not _TIPS
    )
    with caplog.at_level(logging.DEBUG, logger="django_ag_ui.agent"):
        await _run(server, _body("week"))
    (line,) = [r.getMessage() for r in caplog.records if r.getMessage().startswith("guides")]
    assert "loaded=['week-first']" in line
    assert "drag-help:missing_tools" in line
    assert "tips:not_visible" in line
    assert "Open the week first." not in line and "Answer in one line." not in line


def test_the_selection_is_not_read_when_debug_is_off(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="django_ag_ui.agent"):
        _log_selection(RunAgentInput.model_validate_json(_body("week")), object())
    assert not caplog.records


async def test_a_guide_loaded_on_one_route_stays_offered_on_the_next() -> None:
    seen = _Seen(_load("agenda-tips"))
    server = _server(seen, _WEEK, _AGENDA)
    first = await _run(server, _body("agenda"))
    await _run(server, _body("week", messages=_resent(first, "And now?"), run_id="r2"))
    second = seen.infos[-1].instructions or ""
    assert _offered(second, _AGENDA)
    assert "Open the week first." in second


async def test_a_guide_whose_load_was_refused_is_not_kept() -> None:
    seen = _Seen(_load("agenda-tips"))
    server = _server(seen, _WEEK, _AGENDA, _TIPS)
    first = await _run(server, _body("week"))
    assert "No capability found" in first
    await _run(server, _body("week", messages=_resent(first, "And now?"), run_id="r2"))
    assert not _offered(seen.infos[-1].instructions or "", _AGENDA)


async def test_an_auto_loaded_guide_is_not_kept_across_routes() -> None:
    seen = _Seen()
    server = _server(seen, _WEEK, _AGENDA)
    first = await _run(server, _body("week"))
    await _run(server, _body("agenda", messages=_resent(first, "And now?"), run_id="r2"))
    second = seen.infos[-1].instructions or ""
    assert "Open the week first." not in second
    assert not _offered(second, _WEEK)


async def test_a_kept_guide_is_still_hidden_by_guide_visible() -> None:
    seen = _Seen(_load("agenda-tips"))
    hide = {"on": False}
    server = _server(seen, _AGENDA, guide_visible=lambda _r, _g: not hide["on"])
    first = await _run(server, _body("agenda"))
    hide["on"] = True
    await _run(server, _body("week", messages=_resent(first, "And now?"), run_id="r2"))
    assert not _offered(seen.infos[-1].instructions or "", _AGENDA)


async def _unchanged(run_input: Any) -> tuple[Any, list[Any], bool]:
    return run_input, [], False


@pytest.mark.django_db(transaction=True)
async def test_guide_visible_reads_the_database_on_a_headless_run() -> None:
    await get_user_model().objects.acreate(username="tips")
    seen = _Seen()
    view = DjangoAGUIView(
        ToolRegistry(),
        model=FunctionModel(stream_function=seen),
        csrf_exempt=True,
        run_store=DefaultRunStore(),
        guides=[_AGENDA, _TIPS],
        guide_visible=lambda _r, g: get_user_model().objects.filter(username=g.name).exists(),
    )
    request = AuthedAsyncRequestFactory().post("/agent/", data=b"", content_type="text/plain")
    run_input = AGUIAdapter.build_run_input(_body("agenda"))
    owner = await view.start_headless(request, run_input, timeout=30, prepare=_unchanged)
    await owner.wait()
    assert _offered(seen.instructions, _TIPS)
    assert not _offered(seen.instructions, _AGENDA)


async def test_a_resumed_runs_server_history_keeps_what_it_loaded() -> None:
    server = _server(_Seen(), _WEEK, _AGENDA)
    history = [
        ModelRequest(parts=[UserPromptPart(content="Move it.")]),
        ModelResponse(parts=[LoadCapabilityCallPart(args={"id": "agenda-tips"}, tool_call_id="c")]),
        ModelRequest(parts=[LoadCapabilityReturnPart(content={"message": "x"}, tool_call_id="c")]),
    ]
    run_input = RunAgentInput.model_validate_json(_body("week"))
    request = AuthedRequestFactory().post("/agent/")
    session = server._view._session(request, run_input, message_history=history)
    assert [guide.name for guide in session.guide_selection.catalog] == ["agenda-tips"]


@pytest.mark.django_db(transaction=True)
async def test_guide_visible_runs_once_per_guide_on_a_queued_run() -> None:
    calls: list[str] = []

    def visible(request: HttpRequest, guide: Guide) -> bool:
        calls.append(guide.name)
        return True

    class _Late:
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    server = queued_server(queued_model(), _Late(), guides=[_TIPS], guide_visible=visible)
    queue = WorkerQueue(AGUIHeadlessRunner(server))
    await queued_route(server, "endpoint")(queued_post(queued_body("r1")))
    await queue.work()
    assert calls == ["tips"]
