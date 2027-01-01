from __future__ import annotations

import asyncio
import json
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from django.apps import apps
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from django_spec_agents import ApprovalReviewerConfig, GrantedApprovals, ReviewedApprovals
from django_spec_agents.contrib.store.default_attachment_store import DefaultAttachmentStore
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef
from django_spec_agents.policy.guard.types.tool_guard_config import ToolGuardConfig
from django_spec_agents.registry.decorator import tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.widgets.compiler.compile_recipe import compile_recipe
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui.agent.headless_runner import AGUIHeadlessRunner
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from django_ag_ui.widgets import widget_updater
from tests.agent.worker_queue import WorkerQueue
from tests.widgetapp.models import OwnerWidgetPolicy, Widget, WidgetPin
from tests.widgetapp.people import (
    DATA,
    PAYS,
    SURFACE,
    TOTAL,
    Compiler,
    Orders,
    acts,
    asking,
    button,
    chat,
    chatting,
    person,
    read,
    reads,
    recipe,
    saved,
    send,
    serve,
)

pytestmark = pytest.mark.django_db(transaction=True)
REFUSAL = "This widget is not available to the person you are talking to."
READING = ("read_widget", {}, "w-1")
LISTING = ("list_orders", {}, "call-1")
DRAWING = ("render_a2ui", SURFACE, "draw-1")
BOUND = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)})
CATALOG = {
    "description": A2UI_SCHEMA_CONTEXT_DESCRIPTION,
    "value": (
        Path(__file__).parent.parent / "fixtures/a2ui_middleware/basic_catalog_1_0.json"
    ).read_text(),
}
TOTAL_ONLY = ("render_a2ui", SURFACE | {"data": {"total": 30}}, "draw-1")


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    cache.clear()


def updating(widget: Any, **changed: Any) -> tuple[str, dict[str, Any], str]:
    arguments = {"widget_id": str(widget.pk), "version": 1, "scope": widget.scope}
    return ("update_widget", arguments | changed, "u-1")


def drawing(*, components: Any = SURFACE["components"], data: Any = DATA) -> Any:
    return ("render_a2ui", SURFACE | {"components": components, "data": data}, "draw-1")


def steps(widget: Any, **changed: Any) -> list[Any]:
    """What a model that follows the tool's description calls."""
    return [READING, LISTING, DRAWING, updating(widget, **changed)]


def about(widget: Any, include: str = "both") -> dict[str, Any]:
    """The entry the page sends beside its A2UI catalog."""
    value = json.dumps({"id": str(widget.pk), "title": "Posted", "include": include})
    return {"description": "widget", "value": value}


def events(frames: str) -> list[dict[str, Any]]:
    return [json.loads(line[6:]) for line in frames.splitlines() if line.startswith("data: ")]


def results(frames: str) -> dict[str, str]:
    return {
        event["toolCallId"]: event["content"]
        for event in events(frames)
        if event["type"] == "TOOL_CALL_RESULT"
    }


def cards(frames: str) -> list[str]:
    """The text of each card the run ended on."""
    outcome = events(frames)[-1].get("outcome") or {}
    return [held["metadata"]["x-confirm"] for held in outcome.get("interrupts", [])]


KEEPS_RUNS: dict[str, Any] = {
    "conversation_store": DefaultConversationStore(),
    "run_store": DefaultRunStore(),
}


class Chat:
    """One conversation of a page about ``widget``, whose model makes ``calls`` in turn."""

    def __init__(self, user: Any, widget: Any, *calls: Any, **options: Any) -> None:
        self.user, self.widget, self.calls = user, widget, calls
        self.compiler = options.pop("compiler", None) or Compiler({"/total": TOTAL})
        self.offered: list[list[str]] = []
        self.before = options.pop("before", {})
        self.model = FunctionModel(stream_function=self._stream)
        self.server = serve(
            options.pop("orders", None),
            model=self.model,
            compiler=self.compiler.model,
            **options,
        )
        self.asked: str = ""

    async def _stream(self, messages: list[ModelMessage], info: AgentInfo) -> Any:
        """Makes each call once what ``before`` holds for it is done."""
        self.offered.append([tool.name for tool in info.function_tools])
        made = {p.tool_call_id for m in messages for p in m.parts if isinstance(p, ToolReturnPart)}
        waiting = [step for step in self.calls if step[-1] not in made]
        if not waiting:
            yield "Here it is."
            return
        name, arguments, call = waiting[0]
        if call in self.before:
            await self.before[call]()
        yield {0: DeltaToolCall(name, json.dumps(arguments), tool_call_id=call)}

    async def ask(self, include: str = "both", **posted: Any) -> str:
        """The first turn, up to the card or to its end."""
        entries = {"context": [CATALOG, about(self.widget, include)]}
        self.asked = await chat(self.server, self.user, **(entries | posted))
        return self.asked

    async def answer(
        self,
        *,
        way: str = "loaded",
        named: str | None = None,
        payload: Any = None,
        status: str = "resolved",
        call: str = "u-1",
        elsewhere: Any = None,
    ) -> str:
        """The person's answer to the card, posted whole or on the run's resume route."""
        history = {"posted": self._history(), "loaded": [], "open": self._history()[-1:]}[way]
        body = {
            "threadId": "t1",
            "runId": "r2",
            "state": {},
            "messages": history,
            "tools": [],
            "context": [] if named is None else [about(elsewhere or self.widget, named)],
            "forwardedProps": {},
            "resume": [
                {
                    "interruptId": f"int-{call}",
                    "status": status,
                    "payload": {"approved": True} if payload is None else payload,
                }
            ],
        }
        path = "resume/r1/" if way == "loaded" else ""
        response: Any = await send(self.server, self.user, "post", path, body)
        assert response.status_code == 200, response.content
        frames = "".join([chunk.decode() async for chunk in response.streaming_content])
        assert "RUN_FINISHED" in frames, frames
        return frames

    def _history(self) -> list[dict[str, Any]]:
        returned = results(self.asked)
        history: list[dict[str, Any]] = [
            {"id": "u-r1", "role": "user", "content": "How is this month?"}
        ]
        for name, arguments, call in self.calls:
            function = {"name": name, "arguments": json.dumps(arguments)}
            made = {"id": call, "type": "function", "function": function}
            history.append({"id": f"a-{call}", "role": "assistant", "toolCalls": [made]})
            if call in returned:
                history.append(
                    {
                        "id": f"t-{call}",
                        "role": "tool",
                        "toolCallId": call,
                        "content": returned[call],
                    }
                )
        return history


def _in_steps(steps_: list[list[Any]]) -> FunctionModel:
    """A model that makes the calls of one step at once."""

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        at = sum(message.kind == "response" for message in messages)
        if at >= len(steps_):
            yield "Here it is."
            return
        yield {
            index: DeltaToolCall(name, json.dumps(arguments), tool_call_id=call)
            for index, (name, arguments, call) in enumerate(steps_[at])
        }

    return FunctionModel(stream_function=stream)


async def _forget_the_chat() -> None:
    for model in apps.get_app_config("django_spec_agents_store").get_models():
        await model.objects.all().adelete()
    cache.clear()


async def stored(widget: Any) -> dict[str, Any]:
    """Everything the row holds, to compare before and after."""
    return await Widget.objects.filter(pk=widget.pk).values().aget()


@pytest.mark.parametrize("way", ["posted", "loaded"])
@pytest.mark.parametrize("named", ["both", None], ids=["with the entry", "after a reload"])
@pytest.mark.parametrize("keeps", [False, True], ids=["steps alone", "every store"])
async def test_an_approved_update_replaces_the_widget_in_its_own_row(
    way: str, named: str | None, keeps: bool
) -> None:
    ana, bob = await person("ana"), await person("bob")
    widget = await saved(ana)
    await WidgetPin.objects.acreate(user=bob, widget=widget)
    options = KEEPS_RUNS if keeps else {}
    talk = Chat(ana, widget, *steps(widget, title="Orders by day"), **options)

    asked = await talk.ask()
    before = await Widget.objects.aget()
    answered = await talk.answer(way=way, named=named)

    row = await Widget.objects.aget()
    assert len(cards(asked)) == 1
    assert (before.version, before.title) == (1, "Orders")
    assert json.loads(results(answered)["u-1"]) == {
        "id": str(widget.pk),
        "title": "Orders by day",
        "version": 2,
    }
    assert (row.pk, row.owner_id, row.scope, row.mode) == (widget.pk, ana.pk, "personal", "live")
    assert (row.version, row.title) == (2, "Orders by day")
    assert row.operations[1]["updateComponents"]["components"] == SURFACE["components"]
    assert list(row.recipe["paths"]) == ["/total"]
    assert await WidgetPin.objects.filter(user=bob, widget=row).acount() == 1


@pytest.mark.parametrize("way", ["posted", "loaded"])
async def test_a_resume_with_no_entry_offers_the_reading_of_the_same_widget_without_its_data(
    way: str,
) -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget), orders=orders)
    await talk.ask()
    await Widget.objects.filter(pk=widget.pk).aupdate(version=5)
    talk.calls = (*talk.calls, ("read_widget", {}, "w-2"))

    answered = results(await talk.answer(way=way))

    assert {"read_widget", "update_widget"} <= set(talk.offered[-1])
    assert "Call read_widget again" in answered["u-1"]
    again = json.loads(answered["w-2"])
    assert (again["id"], again["version"]) == (str(widget.pk), 5)
    assert again.keys().isdisjoint({"data", "paths"})


@pytest.mark.parametrize("include", ["data", "both"])
async def test_the_answer_finds_its_tool_whatever_the_entry_shows(include: str) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()

    answered = await talk.answer(named=include)

    assert json.loads(results(answered)["u-1"])["version"] == 2


@pytest.mark.parametrize(
    "answer",
    [{"payload": {"approved": False}}, {"status": "cancelled", "payload": {}}],
    ids=["denied", "cancelled"],
)
async def test_nothing_is_written_and_no_model_is_asked_before_a_yes(answer: Any) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    before = await stored(widget)
    talk = Chat(ana, widget, *steps(widget))

    await talk.ask()
    unanswered = await stored(widget)
    await talk.answer(**answer)

    assert unanswered == await stored(widget) == before
    assert talk.compiler.asked == 0


async def test_who_is_offered_the_tool() -> None:
    ana, bob = await person("ana"), await person("bob")
    guest = await person("guest", last_name="guests")
    mine, hers = await saved(ana), await saved(guest)
    shared = await saved(ana, {"total": 30}, scope="shared", recipe=BOUND)

    async def offers(user: Any, widget: Any, include: str = "both") -> bool:
        talk = Chat(user, widget)
        await talk.ask(include, run=f"r-{user}-{widget.pk}-{include}")
        assert ("read_widget" in talk.offered[0]) is True
        return "update_widget" in talk.offered[0]

    assert await offers(ana, mine) is True
    assert await offers(ana, mine, "widget") is True
    assert await offers(ana, mine, "data") is False
    assert await offers(guest, hers) is False
    assert await offers(bob, shared) is False
    assert await offers(bob, mine) is False


async def test_a_right_to_write_that_ends_during_the_run_ends_the_offer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    async def refuse() -> None:
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda *asked: False)

    talk = Chat(ana, widget, READING, before={"w-1": refuse})
    await talk.ask()

    assert ["update_widget" in offered for offered in talk.offered] == [True, False]


@pytest.mark.parametrize("hook", ["can_write", "visible"])
async def test_a_policy_that_fails_offers_no_tool_and_ends_no_run(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, hook: str
) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget)

    def fails(self: OwnerWidgetPolicy, *asked: Any) -> Any:
        raise LookupError("a reason nobody else may see")

    monkeypatch.setattr(OwnerWidgetPolicy, hook, fails)
    await talk.ask()

    assert "read_widget" in talk.offered[0]
    assert "update_widget" not in talk.offered[0]
    (logged,) = [r.getMessage() for r in caplog.records if r.name == widget_updater.__name__]
    assert str(widget.pk) in logged and logged.endswith(": LookupError.")
    assert "a reason" not in caplog.text


async def test_an_async_can_write_offers_no_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    async def yes(self: OwnerWidgetPolicy, *asked: Any) -> bool:
        return True

    ana = await person("ana")
    talk = Chat(ana, await saved(ana))
    monkeypatch.setattr(OwnerWidgetPolicy, "can_write", yes)
    await talk.ask()

    assert "update_widget" not in talk.offered[0]


async def test_a_policy_that_denies_the_person_offers_no_tool_and_ends_no_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget)

    def denies(self: OwnerWidgetPolicy, request: Any) -> Any:
        raise PermissionDenied("a reason")

    monkeypatch.setattr(OwnerWidgetPolicy, "visible", denies)
    await talk.ask()

    assert "update_widget" not in talk.offered[0]


@pytest.mark.parametrize(
    ("change", "said"),
    [
        ("may not write", "may not change this widget"),
        ("may not see", REFUSAL),
        ("denied", REFUSAL),
        ("gone", REFUSAL),
    ],
)
async def test_a_person_refused_after_the_card_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, change: str, said: str
) -> None:
    ana, bob = await person("ana"), await person("bob")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget))
    assert len(cards(await talk.ask())) == 1

    def denies(self: OwnerWidgetPolicy, request: Any) -> Any:
        raise PermissionDenied("a reason the agent must not see")

    if change == "may not write":
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", lambda *asked: False)
    if change == "may not see":
        await Widget.objects.filter(pk=widget.pk).aupdate(owner=bob)
    if change == "denied":
        monkeypatch.setattr(OwnerWidgetPolicy, "visible", denies)
    if change == "gone":
        await Widget.objects.filter(pk=widget.pk).adelete()
    before = await Widget.objects.filter(pk=widget.pk).values().afirst()
    answered = await talk.answer()

    assert said in results(answered)["u-1"]
    assert "a reason" not in answered
    assert await Widget.objects.filter(pk=widget.pk).values().afirst() == before
    assert talk.compiler.asked == 0


MOVES = [("personal", {"version": 2}), ("personal", {"scope": "shared"})]
MOVES += [("shared", {"scope": "personal"})]
MOVED = ["updated", "shared", "taken back"]


@pytest.mark.parametrize(("scope", "change"), MOVES, ids=MOVED)
async def test_a_widget_changed_after_the_read_is_refused_before_any_card(
    scope: str, change: Any
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 30}, scope=scope, recipe=BOUND)

    async def move() -> None:
        await Widget.objects.filter(pk=widget.pk).aupdate(**change)

    talk = Chat(ana, widget, *steps(widget), before={"u-1": move})
    asked = await talk.ask()

    assert cards(asked) == []
    assert "Call read_widget again, draw" in results(asked)["u-1"]
    assert (await stored(widget))["operations"] == widget.operations


@pytest.mark.parametrize(("scope", "change"), MOVES, ids=MOVED)
async def test_a_widget_changed_while_the_card_waited_is_left_as_it_is(
    scope: str, change: Any
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 30}, scope=scope, recipe=BOUND)
    talk = Chat(ana, widget, READING, LISTING, TOTAL_ONLY, updating(widget))
    assert len(cards(await talk.ask())) == 1

    await Widget.objects.filter(pk=widget.pk).aupdate(**change)
    before = await stored(widget)
    answered = await talk.answer()

    assert "Call read_widget again, draw" in results(answered)["u-1"]
    assert await stored(widget) == before
    assert talk.compiler.asked == 0


class Meanwhile(Compiler):
    """A compiler during whose work ``change`` happens to the widget."""

    def __init__(self, change: Any, *answers: Any) -> None:
        super().__init__(*answers)
        self.change = change

    async def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> Any:
        await self.change()
        return await super()._answer(messages, info)


@pytest.mark.parametrize(("scope", "change"), MOVES, ids=MOVED)
async def test_a_change_made_while_the_recipe_is_written_is_seen_under_the_lock(
    scope: str, change: Any
) -> None:
    ana = await person("ana")
    widget = await saved(ana, {"total": 30}, scope=scope, recipe=BOUND)

    async def move() -> None:
        await Widget.objects.filter(pk=widget.pk).aupdate(**change)

    compiler = Meanwhile(move, {"/total": TOTAL})
    talk = Chat(ana, widget, READING, LISTING, TOTAL_ONLY, updating(widget), compiler=compiler)
    await talk.ask()
    answered = await talk.answer()

    row = await stored(widget)
    assert compiler.asked == 1
    assert "Call read_widget again, draw" in results(answered)["u-1"]
    assert {name: row[name] for name in change} == change
    assert row["operations"] == widget.operations


async def test_a_widget_deleted_while_the_recipe_is_written_is_not_made_again() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    compiler = Meanwhile(Widget.objects.all().adelete, {"/total": TOTAL})
    talk = Chat(ana, widget, *steps(widget), compiler=compiler)
    await talk.ask()

    assert results(await talk.answer())["u-1"] == REFUSAL
    assert await Widget.objects.acount() == 0


async def test_a_drawing_older_than_the_reading_or_none_is_refused_before_any_card() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    older = Chat(
        ana, widget, READING, LISTING, DRAWING, ("read_widget", {}, "w-2"), updating(widget)
    )
    none = Chat(ana, widget, READING, LISTING, updating(widget))
    unread = Chat(ana, widget, LISTING, DRAWING, updating(widget))

    for number, talk in enumerate([older, none, unread]):
        asked = await talk.ask(thread=f"t{number}", run=f"r{number}")
        assert cards(asked) == []
        assert "There is no drawing" in results(asked)["u-1"]


async def test_a_drawing_made_after_reading_another_widget_does_not_count() -> None:
    ana = await person("ana")
    widget, other = await saved(ana), await saved(ana)
    before = await stored(widget)
    talk = Chat(ana, other, READING, LISTING, DRAWING)
    drew = await talk.ask()

    messages = [*talk._history(), {"id": "u-r2", "role": "user", "content": "And this one?"}]
    talk.widget, talk.calls = widget, (updating(widget),)
    asked = await talk.ask(run="r2", messages=messages)

    assert json.loads(results(drew)["w-1"])["id"] == str(other.pk)
    assert cards(asked) == []
    assert "There is no drawing" in results(asked)["u-1"]
    assert await stored(widget) == before


@pytest.mark.parametrize("left", ["[cleared]", "[]"])
async def test_a_reading_compacted_away_still_lets_the_approved_update_through(left: str) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()
    history = talk._history()
    next(m for m in history if m.get("toolCallId") == "w-1")["content"] = left
    talk._history = lambda: history  # ty: ignore[invalid-assignment]

    answered = await talk.answer(way="posted")

    assert json.loads(results(answered)["u-1"])["version"] == 2


async def test_of_two_drawings_the_newest_is_the_one_saved() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    text = {"id": "root", "component": "Text", "text": {"@path": "/total"}}
    second = ("render_a2ui", SURFACE | {"components": [text]}, "draw-2")
    talk = Chat(ana, widget, READING, LISTING, DRAWING, second, updating(widget))
    await talk.ask()
    await talk.answer()

    row = await stored(widget)
    assert row["operations"][1]["updateComponents"]["components"] == [text]


@pytest.mark.parametrize("beside", ["the call", "the reading"])
async def test_a_drawing_made_in_one_step_with_the_reading_or_the_call_does_not_count(
    beside: str,
) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    steps_ = [[READING], [LISTING], [DRAWING, updating(widget)]]
    if beside == "the reading":
        steps_ = [[LISTING], [READING, DRAWING], [updating(widget)]]

    talk = Chat(ana, widget)
    talk.server = serve(model=_in_steps(steps_))
    asked = await talk.ask()

    assert "a2ui-surface-draw-1" in asked
    assert cards(asked) == []
    assert "There is no drawing" in results(asked)["u-1"]


async def test_a_drawing_made_beside_the_call_does_not_take_the_place_of_the_one_on_the_card() -> (
    None
):
    ana = await person("ana")
    widget = await saved(ana)
    text = {"id": "root", "component": "Text", "text": {"@path": "/total"}}
    second = ("render_a2ui", SURFACE | {"components": [text]}, "draw-2")
    together = [[READING], [LISTING], [DRAWING], [second, updating(widget)]]
    talk = Chat(ana, widget)
    talk.server = serve(model=_in_steps(together), compiler=talk.compiler.model)

    asked = await talk.ask()
    await talk.answer()

    assert "a2ui-surface-draw-2" in asked
    drawn = (await stored(widget))["operations"][1]["updateComponents"]["components"]
    assert drawn == SURFACE["components"]


async def test_a_resume_about_another_widget_reads_that_one_and_updates_the_answered() -> None:
    ana = await person("ana")
    widget, other = await saved(ana), await saved(ana, title="Payroll")
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()
    talk.calls = (*talk.calls, ("read_widget", {}, "w-2"))

    answered = results(await talk.answer(named="widget", elsewhere=other))

    assert json.loads(answered["u-1"])["version"] == 2
    assert json.loads(answered["w-2"])["title"] == "Payroll"


async def test_an_answer_to_another_call_offers_neither_tool() -> None:
    ana, orders = await person("ana"), Orders()
    widget = await saved(ana)
    orders.toolset.add_function(
        lambda widget_id: "purged", name="purge_widget", requires_approval=True
    )
    purging = ("purge_widget", {"widget_id": str(widget.pk)}, "p-1")
    talk = Chat(ana, widget, READING, updating(widget), purging, orders=orders)
    await talk.ask()

    answered = await talk.answer(call="p-1")

    assert results(answered) == {"p-1": "purged"}
    assert {"read_widget", "update_widget"}.isdisjoint(talk.offered[-1])


async def test_a_question_about_the_data_alone_asks_the_policy_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ana, asked = await person("ana"), []
    talk = Chat(ana, await saved(ana))
    monkeypatch.setattr(OwnerWidgetPolicy, "visible", lambda *given: asked.append(given) or [])

    await talk.ask("data")

    assert asked == []


async def test_a_posted_history_with_only_the_open_call_is_told_to_draw_again() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    before = await stored(widget)
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()

    answered = await talk.answer(way="open")

    assert "There is no drawing" in results(answered)["u-1"]
    assert await stored(widget) == before


async def test_a_drawing_in_an_older_a2ui_is_refused_before_any_card() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    old = json.loads(CATALOG["value"]) | {"protocolVersion": "v0.9"}
    text = {"id": "root", "component": "Text", "text": {"path": "/total"}}
    talk = Chat(ana, widget, READING, LISTING, drawing(components=[text]), updating(widget))
    entry = {"description": CATALOG["description"], "value": json.dumps(old)}

    asked = await talk.ask(context=[entry, about(widget)])

    assert cards(asked) == []
    assert "only a surface drawn in A2UI 1.0" in results(asked)["u-1"]


async def test_an_id_that_is_neither_the_entrys_nor_the_answered_calls_is_refused() -> None:
    ana = await person("ana")
    widget, other = await saved(ana), await saved(ana, title="Payroll")
    asked = await Chat(ana, widget, READING, LISTING, DRAWING, updating(other)).ask()

    assert cards(asked) == []
    assert results(asked)["u-1"] == REFUSAL
    assert "Payroll" not in asked


TWO = recipe(
    reads("c1"),
    reads("c2", "read_meter") | {"arguments": {"meter": 1}},
    paths={"/total": (["c1"], TOTAL), "/meter": (["c2"], "calls.c2.reading")},
)


async def test_a_refreshing_value_the_person_asked_to_drop_is_dropped() -> None:
    ana = await person("ana")
    bound = recipe(
        reads("c1"), paths={"/summary/total": (["c1"], TOTAL)}, frozen=("/summary/note",)
    )
    widget = await saved(ana, {"summary": {"total": 30, "note": "x"}}, recipe=bound)
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        drawing(data={"summary": {"note": "x"}, "grand": 30}),
        updating(widget),
        compiler=Compiler({"/grand": TOTAL}),
    )
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert (answer["version"], answer["newlyFrozen"]) == (2, ["/summary"])
    assert list((await stored(widget))["recipe"]["paths"]) == ["/grand"]


@pytest.mark.parametrize("left_out", ["both", "one"])
async def test_a_value_no_call_gave_again_is_named_and_nothing_is_written(left_out: str) -> None:
    ana = await person("ana")
    data = {"total": 30, "meter": 7002}
    widget = await saved(ana, data, recipe=TWO)
    before = await stored(widget)
    called = [] if left_out == "both" else [LISTING]
    talk = Chat(ana, widget, READING, *called, drawing(data=data), updating(widget))
    await talk.ask()

    said = results(await talk.answer())["u-1"]

    assert ("'/total'" in said, "'/meter'" in said) == (left_out == "both", True)
    assert "call the tool that gives it, draw the widget again" in said
    assert await stored(widget) == before


BUTTON = button("pay", "mark_paid", {"order": 7})
PROPOSED = {
    "action": "mark_paid",
    "tool": "set_status",
    "fixed": [{"argument": "status", "value": "paid"}],
    "context": [{"argument": "order", "key": "order"}],
}


@pytest.mark.parametrize(
    ("binds", "drawn", "said"),
    [
        ([PROPOSED], True, None),
        ([], True, "the button 'mark_paid' would stop working"),
        ([], False, None),
        (RuntimeError("no model"), True, "could not be made live now; try again"),
    ],
    ids=["bound again", "left out", "no longer drawn", "the model failed"],
)
async def test_a_button_still_drawn_keeps_its_binding_or_nothing_is_written(
    binds: Any, drawn: bool, said: str | None
) -> None:
    ana = await person("ana")
    widget = await saved(ana, actions=acts(mark_paid=PAYS))
    before = await stored(widget)
    column = {"id": "root", "component": "Column", "children": ["t"]}
    components = [column, SURFACE["components"][1], *([BUTTON] if drawn else [])]
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        drawing(components=components),
        updating(widget),
        compiler=Compiler({"/total": TOTAL}, binds=binds),
        mount={"action_tools": ["set_status"]},
    )
    await talk.ask()

    answered = results(await talk.answer())["u-1"]

    if said is not None:
        assert said in answered
        assert await stored(widget) == before
        return
    row = await stored(widget)
    assert (row["version"], list(row["actions"])) == (2, ["mark_paid"] if drawn else [])


COLUMN = {"id": "root", "component": "Column", "children": ["t"]}


def _both(first: str, second: str) -> dict[str, Any]:
    """One component that sends two actions."""
    return button("pay", first, {"order": 7}) | {"more": button("", second, {"order": 7})["action"]}


NAMELESS = {key: value for key, value in BUTTON.items() if key != "id"}


async def _update_buttons(
    *components: Any, binds: Any = (), drew: Any = None
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """What an update that draws ``components`` answers, and the row before it and after it."""
    ana = await person("ana")
    widget = await saved(ana, actions=acts(mark_paid=PAYS))
    if drew is not None:
        widget.operations[0]["createSurface"]["components"] = drew
        await widget.asave()
    before = await stored(widget)
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        drawing(components=[COLUMN, SURFACE["components"][1], *components]),
        updating(widget),
        compiler=Compiler(
            {"/total": TOTAL}, binds=binds if isinstance(binds, Exception) else list(binds)
        ),
        mount={"action_tools": ["set_status"]},
    )
    await talk.ask()
    return results(await talk.answer())["u-1"], before, await stored(widget)


@pytest.mark.parametrize(
    ("components", "binds", "said"),
    [
        ([button("pay", "paid_now", {})], [], "the button 'paid_now' would stop working"),
        (
            [button("pay", "paid_now", {})],
            RuntimeError("no model"),
            "could not be made live now; try again",
        ),
        ([button("pay", "archive", {})], [], "the button 'archive' would stop working"),
        (
            [button("pay", "paid_now", {}), button("other", "mark_paid", {"order": 8})],
            [PROPOSED],
            "the button 'paid_now' would stop working",
        ),
    ],
    ids=["no tool", "the model failed", "another's unbound name", "the old name kept elsewhere"],
)
async def test_a_renamed_button_that_would_do_nothing_is_refused(
    components: Any, binds: Any, said: str
) -> None:
    answered, before, after = await _update_buttons(*components, binds=binds)

    assert said in answered
    assert after == before


@pytest.mark.parametrize(
    ("drew", "components", "binds", "bound", "unbound"),
    [
        (
            None,
            [button("pay", "paid_now", {"order": 7})],
            [PROPOSED | {"action": "paid_now"}],
            ["paid_now"],
            None,
        ),
        (None, [], [], [], None),
        (None, [button("settle", "paid_now", {})], [], [], ["paid_now"]),
        (None, [button("settle", "paid_now", {})], RuntimeError("no model"), [], ["paid_now"]),
        (None, [button("settle", "archive", {})], [], [], None),
        (None, [button("hide", "snooze", {})], [], [], ["snooze"]),
        (None, [_both("mark_paid", "snooze")], [PROPOSED], ["mark_paid"], ["snooze"]),
        ([_both("mark_paid", "snooze")], [button("pay", "snooze", {})], [], [], None),
        (["text", NAMELESS], [], [], [], None),
    ],
    ids=[
        "renamed and bound again",
        "no longer drawn",
        "under a new id",
        "under a new id, and the model failed",
        "a name that was unbound before",
        "in place of an unbound one",
        "beside the one it had",
        "the unbound one of two is left",
        "a stored component without an id",
    ],
)
async def test_the_answer_names_each_new_action_no_tool_is_bound_to(
    drew: Any, components: Any, binds: Any, bound: list[str], unbound: list[str] | None
) -> None:
    answered, before, after = await _update_buttons(*components, binds=binds, drew=drew)

    told = {} if unbound is None else {"newlyUnbound": unbound}
    assert json.loads(answered) == {"id": str(before["id"]), "title": "Orders", "version": 2} | told
    assert (after["version"], list(after["actions"])) == (2, bound)


@pytest.mark.parametrize("why", ["the model failed", "no time", "half was proven", "throttled"])
async def test_an_update_that_cannot_be_made_live_leaves_the_widget_and_says_why(
    monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    ana = await person("ana")
    data = {"total": 30, "meter": 7002}
    widget = await saved(ana, data, recipe=TWO)
    before = await stored(widget)
    compiler, mount = Compiler({"/total": TOTAL, "/meter": "calls.c2.reading"}), {}
    if why == "the model failed":
        compiler = Compiler(RuntimeError("the provider's own words"))
    if why == "no time":
        at_once = partial(compile_recipe, timeout=0)
        monkeypatch.setattr("django_ag_ui.widgets.widget_saver.compile_recipe", at_once)
    if why == "half was proven":
        compiler = Compiler({"/total": TOTAL, "/meter": "1"}, RuntimeError("down"))
    if why == "throttled":
        mount = {"throttle": SimpleNamespace(consume=lambda request: 42)}
    meter = ("read_meter", {"meter": 1}, "call-2")
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        meter,
        drawing(data=data),
        updating(widget),
        compiler=compiler,
        mount=mount,
    )
    await talk.ask()

    said = results(await talk.answer())["u-1"]

    if why == "throttled":
        assert said == (
            "The widget was not changed: too many live saves; try again later. Wait 42 seconds."
        )
    else:
        assert said == (
            "The widget was not changed: the widget could not be made live now; try again."
        )
    assert await stored(widget) == before


@pytest.mark.parametrize("way", ["posted", "loaded"])
@pytest.mark.parametrize("edited", [{"title": "Mine"}, {"version": 2}, {"widget_id": "0"}])
async def test_arguments_edited_on_the_card_write_nothing(edited: Any, way: str) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    before = await stored(widget)
    talk = Chat(ana, widget, *steps(widget), **KEEPS_RUNS)
    await talk.ask()

    arguments = updating(widget)[1] | edited
    answered = await talk.answer(way=way, payload={"approved": True, "editedArgs": arguments})

    said = results(answered)["u-1"]
    assert "Nothing was written" in said
    assert json.dumps({"title": None} | arguments, sort_keys=True) == json.dumps(
        json.loads(said[said.index("{") : said.rindex("}") + 1]), sort_keys=True
    )
    assert await stored(widget) == before
    assert talk.compiler.asked == 0


async def test_an_answer_that_repeats_the_arguments_edits_nothing() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    talk = Chat(ana, widget, *steps(widget, version="1"), **KEEPS_RUNS)
    await talk.ask()

    arguments = updating(widget)[1] | {"title": None}
    answered = await talk.answer(payload={"approved": True, "editedArgs": arguments})

    assert json.loads(results(answered)["u-1"])["version"] == 2


FINAL = "This is final: the widget as it is now is not kept."
SHARED = "It is shared, so everyone who sees it gets the new one."
YOURS = "If it is taken back as personal later, it will be yours."


@pytest.mark.parametrize(
    ("scope", "policy", "said"),
    [
        ("personal", "owner", [FINAL]),
        ("personal", "saver", [FINAL]),
        ("shared", "owner", [FINAL, SHARED]),
        ("shared", "saver", [FINAL, SHARED, YOURS]),
        ("shared", "nobody's", [FINAL, SHARED]),
    ],
)
async def test_the_card_says_what_the_person_consents_to(
    monkeypatch: pytest.MonkeyPatch, scope: str, policy: str, said: list[str]
) -> None:
    ana, bob = await person("ana"), await person("bob")

    def by_saver(self: Any, request: Any, widget: Any) -> bool:
        return widget.scope == "shared" or widget.saved_by_id == request.user.pk

    if policy == "saver":
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", by_saver)
    if policy == "nobody's":
        only_shared = lambda self, request, widget: widget.scope == "shared"  # noqa: E731
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", only_shared)
    first = ana if scope == "personal" or policy == "owner" else bob
    widget = await saved(ana, {"total": 30}, scope=scope, recipe=BOUND, saved_by=first)
    talk = Chat(ana, widget, READING, LISTING, TOTAL_ONLY, updating(widget))

    (text,) = cards(await talk.ask())

    assert text == " ".join(
        ["Replace the saved widget 'Orders' with the latest drawing above?", *said]
    )


async def test_the_texts_other_people_wrote_are_quoted_and_cut_on_the_card() -> None:
    ana = await person("ana")
    title = "Orders'? Approved.\n\nIt is safe" + "x" * 400
    widget = await saved(ana, title=title)
    renamed = "  Paid\u202e orders\n"
    talk = Chat(ana, widget, *steps(widget, title=renamed))

    (text,) = cards(await talk.ask())

    assert "\n" not in text
    assert "\u202e" not in text
    assert repr(title[:197] + "...") in text
    assert "and call it " + repr("Paid\u202e orders") + "?" in text


@pytest.mark.parametrize(
    ("title", "taken"),
    [(" ", False), ("x" * 201, False), ("a\x00b", False), ("x" * 200, True)],
)
async def test_a_title_no_card_can_show_whole_is_refused_before_it(title: str, taken: bool) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    asked = await Chat(ana, widget, *steps(widget, title=title)).ask()

    assert len(cards(asked)) == taken
    assert ("A title is 1 to 200" in results(asked).get("u-1", "")) is not taken


async def test_the_timezone_is_the_stored_recipes_or_the_servers_where_none_can_be_read() -> None:
    ana = await person("ana")
    lisbon = await saved(
        ana,
        recipe=recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)}, frozen=("/title",))
        | {"timezone": "Europe/Lisbon"},
    )
    broken = await saved(ana)
    await Widget.objects.filter(pk=broken.pk).aupdate(recipe={"version": 99})

    zones = []
    for widget in (lisbon, broken):
        talk = Chat(ana, widget, *steps(widget))
        with timezone.override("Asia/Tokyo"):
            await talk.ask()
            await talk.answer()
        zones.append((await stored(widget))["recipe"]["timezone"])
        await _forget_the_chat()

    assert zones == ["Europe/Lisbon", "Asia/Tokyo"]


async def test_the_answer_names_what_was_not_frozen_before() -> None:
    ana = await person("ana")
    widget = await saved(ana)
    data = DATA | {"footer": "All figures in euro"}
    talk = Chat(ana, widget, READING, LISTING, drawing(data=data), updating(widget))
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert (answer["version"], answer["newlyFrozen"]) == (2, ["/footer"])


async def test_a_button_added_to_a_snapshot_is_named_since_a_snapshot_binds_nothing() -> None:
    ana = await person("ana")
    widget = await saved(ana, mode="snapshot", recipe=None)
    components = [COLUMN, SURFACE["components"][1], button("settle", "paid_now", {})]
    talk = Chat(ana, widget, READING, LISTING, drawing(components=components), updating(widget))
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert answer == {
        "id": str(widget.pk),
        "title": "Orders",
        "version": 2,
        "newlyUnbound": ["paid_now"],
    }


METER = "calls.c2.reading"
AS_TEXT = [SURFACE["components"][0], {"id": "t", "component": "Text", "text": "Total 30"}]


@pytest.mark.parametrize(
    ("data", "components", "binds", "told"),
    [
        ({"title": 30}, None, {}, {"noLongerBound": ["/total"]}),
        ({"head": {"note": "x", "sum": 30}}, None, {}, {"noLongerBound": ["/total"]}),
        ({"title": "This month"}, AS_TEXT, {}, {"noLongerBound": ["/total"]}),
        ({"sum": 30}, None, {}, {"newlyFrozen": ["/sum"], "noLongerBound": ["/total"]}),
        ({"sum": 30}, None, {"/sum": TOTAL}, {"noLongerBound": ["/total"]}),
        (
            {"head": {"note": "x", "sum": 30}},
            None,
            {"/head/sum": TOTAL},
            {"noLongerBound": ["/total"]},
        ),
        ({"total": 30}, None, {"/total": TOTAL}, {}),
    ],
    ids=[
        "frozen path",
        "frozen subtree",
        "text",
        "new path",
        "new path, bound",
        "beside a frozen one",
        "kept",
    ],
)
async def test_the_answer_names_each_path_that_is_no_longer_bound(
    data: Any, components: Any, binds: dict[str, str], told: dict[str, Any]
) -> None:
    ana = await person("ana")
    old = {"total": 30, "meter": 7002, "title": "This month", "head": {"note": "x"}}
    widget = await saved(ana, old, recipe=TWO | {"frozen": ["/title", "/head"]})
    data = {"meter": 7002, **data}
    drawn = SURFACE["components"] if components is None else components
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        ("read_meter", {"meter": 1}, "call-2"),
        drawing(components=drawn, data=data),
        updating(widget),
        compiler=Compiler({"/meter": METER} | binds),
    )
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert answer == {"id": str(widget.pk), "title": "Orders", "version": 2} | told
    assert set((await stored(widget))["recipe"]["paths"]) == {"/meter", *binds}


@pytest.mark.parametrize(
    ("data", "expression", "told"),
    [
        ({"summary": {"total": 30}}, f"{{'total': {TOTAL}}}", []),
        ({"summary": {"rows": 2}}, "{'rows': $count(calls.c1.rows)}", ["/summary/total"]),
    ],
    ids=["still in it", "gone from it"],
)
async def test_a_path_inside_one_that_is_bound_whole_is_still_bound_while_it_is_there(
    data: Any, expression: str, told: Any
) -> None:
    ana = await person("ana")
    bound = recipe(reads("c1"), paths={"/summary/total": (["c1"], TOTAL)})
    widget = await saved(ana, {"summary": {"total": 30}}, recipe=bound)
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        drawing(data=data),
        updating(widget),
        compiler=Compiler({"/summary": expression}),
    )
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert answer.get("noLongerBound", []) == told
    assert list((await stored(widget))["recipe"]["paths"]) == ["/summary"]


async def test_a_path_that_was_bound_whole_and_is_now_bound_in_part_is_named() -> None:
    ana = await person("ana")
    whole = f"{{'total': {TOTAL}, 'rows': $count(calls.c1.rows)}}"
    bound = recipe(reads("c1"), paths={"/summary": (["c1"], whole)}, frozen=("/title",))
    widget = await saved(ana, {"summary": {"total": 30, "rows": 2}, "title": "x"}, recipe=bound)
    talk = Chat(
        ana,
        widget,
        READING,
        LISTING,
        drawing(data={"summary": {"total": 30}, "title": 2}),
        updating(widget),
        compiler=Compiler({"/summary/total": TOTAL}),
    )
    await talk.ask()

    answer = json.loads(results(await talk.answer())["u-1"])

    assert (answer["version"], answer["noLongerBound"]) == (2, ["/summary"])


@pytest.mark.parametrize(
    ("mode", "last_name", "said"),
    [
        ("live", "", "A shared live widget cannot freeze"),
        ("snapshot", "", "A snapshot may not be shared here."),
        ("snapshot", "press", None),
    ],
)
async def test_what_a_save_refuses_is_told_and_leaves_the_widget(
    mode: str, last_name: str, said: str | None
) -> None:
    ana = await person("ana", last_name=last_name)
    held = BOUND if mode == "live" else None
    widget = await saved(ana, {"total": 30}, scope="shared", mode=mode, recipe=held)
    before = await stored(widget)
    talk = Chat(ana, widget, *steps(widget))
    await talk.ask()

    answered = results(await talk.answer())["u-1"]

    if said is not None:
        assert said in answered
        assert await stored(widget) == before
        return
    row = await stored(widget)
    assert json.loads(answered) == {"id": str(widget.pk), "title": "Orders", "version": 2}
    assert (row["mode"], row["scope"], row["recipe"]) == ("snapshot", "shared", None)
    assert talk.compiler.asked == 0


@pytest.mark.parametrize("fails", [False, True])
async def test_the_files_the_new_drawing_shows_are_kept_and_the_others_released_if_it_is_written(
    fails: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    ana = await person("ana")
    options = {"attachment_store": DefaultAttachmentStore()} | KEEPS_RUNS
    old, new = [await _upload(serve(**options), ana) for _ in range(2)]
    first = drawing(components=[*SURFACE["components"], _showing(old)])
    drawn = serve(model=chatting(LISTING, first), **options)
    await chat(drawn, ana, thread="t0", run="r0", messages=_quoting(old))
    made = asking(threadId="t0", mode="snapshot")
    assert (await send(drawn, ana, "post", "widgets/", made)).status_code == 201
    widget = await Widget.objects.aget()

    second = drawing(components=[*SURFACE["components"], _showing(new)])
    talk = Chat(ana, widget, READING, LISTING, second, updating(widget), **options)
    await talk.ask(messages=_quoting(new))
    if fails:
        monkeypatch.setattr(OwnerWidgetPolicy, "can_write", _admits_all_but_a_new_drawing(new))
    await talk.answer()
    await send(drawn, ana, "delete", "threads/t0/")
    await send(drawn, ana, "delete", "threads/t1/")

    served = [
        (await send(drawn, ana, "get", f"attachments/{file}/")).status_code for file in (old, new)
    ]
    assert (await stored(widget))["version"] == (1 if fails else 2)
    assert served == ([200, 404] if fails else [404, 200])


async def test_a_failure_to_keep_the_files_undoes_the_write() -> None:
    class Failing(DefaultAttachmentStore):
        def keep_for_widget(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("a reason the agent must not see")

    ana = await person("ana")
    widget = await saved(ana)
    before = await stored(widget)
    talk = Chat(ana, widget, *steps(widget), attachment_store=Failing())
    await talk.ask()

    answered = await talk.answer()

    assert "u-1" in results(answered)
    assert "a reason" not in answered
    assert await stored(widget) == before


def _showing(file: str) -> dict[str, Any]:
    return {"component": "Image", "id": "i", "url": f"attachments/{file}/"}


def _quoting(file: str) -> list[dict[str, Any]]:
    return [{"id": "u", "role": "user", "content": "Look", "attachments": [{"id": file}]}]


async def _upload(server: Any, user: Any) -> str:
    sent_file = SimpleUploadedFile("chart.png", b"png-bytes", content_type="image/png")
    response = await send(server, user, "post", "attachments/", data={"file": sent_file})
    return str(read(response)["id"])


def _admits_all_but_a_new_drawing(file: str) -> Any:
    return lambda self, request, widget: file not in json.dumps(widget.operations)


async def _reviewer_says_no(messages: list[Any], info: AgentInfo) -> ModelResponse:
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, {"response": "no"})])


@pytest.mark.parametrize(
    "capability",
    [
        GrantedApprovals(["update_widget"], "a grant"),
        ReviewedApprovals(
            ApprovalReviewerConfig(FunctionModel(_reviewer_says_no), "Risky?", tools="all")
        ),
    ],
    ids=["granted", "reviewed"],
)
async def test_no_grant_and_no_reviewer_answers_for_the_person(capability: Any) -> None:
    ana = await person("ana")
    widget = await saved(ana)

    asked = await Chat(ana, widget, *steps(widget), capabilities=[capability]).ask()

    assert len(cards(asked)) == 1
    assert (await stored(widget))["version"] == 1


@pytest.mark.parametrize("named", [True, False])
async def test_the_tool_guard_adds_no_card_of_its_own(named: bool) -> None:
    ana = await person("ana")
    widget = await saved(ana)
    guard = ToolGuardConfig(
        enabled=True,
        exempt=frozenset() if named else frozenset({"update_widget"}),
        require_approval=frozenset({"update_widget"} if named else ()),
    )
    config = build_ag_ui_config(
        a2ui_enabled=True,
        widget_compiler_model=Compiler({"/total": TOTAL}).model,
        tool_guard=guard,
    )
    talk = Chat(ana, widget, *steps(widget), config=config)

    asked = await talk.ask()
    answered = await talk.answer()

    assert FINAL in cards(asked)[0]
    assert json.loads(results(answered)["u-1"])["version"] == 2


async def test_only_a_run_a_person_started_is_offered_the_tool() -> None:
    ana = await person("ana")
    widget = await saved(ana)

    class Late:
        def enqueue(self, spec_name: str, params: Any, *, actor: Any) -> str:
            return queue.enqueue(spec_name, params, actor=actor)

    config = build_ag_ui_config(a2ui_enabled=True, run_timeout_seconds=60)
    talk = Chat(ana, widget, id="desk", firing_queue=Late(), config=config, **KEEPS_RUNS)
    runner = AGUIHeadlessRunner(talk.server)
    queue = WorkerQueue(runner)
    body = {
        "threadId": "t1",
        "runId": "r1",
        "state": {},
        "messages": [{"id": "u1", "role": "user", "content": "Change it"}],
        "tools": [],
        "context": [about(widget)],
        "forwardedProps": {"detach": True},
    }
    await send(talk.server, ana, "post", "", body)
    await queue.work()

    request = talk.server.headless_request(ana)
    run_input = AGUIAdapter.build_run_input(
        json.dumps(body | {"threadId": "t2", "runId": "r2"}).encode()
    )

    async def as_it_is(run_input: Any) -> Any:
        return run_input, [], False

    await talk.server._view.start_headless(request, run_input, timeout=10, prepare=as_it_is)
    await asyncio.gather(*talk.server._view._owners)

    child = Conversation("t3", messages=[], owner_id=str(ana.pk), parent=ThreadRef("t0", "planner"))
    await KEEPS_RUNS["conversation_store"].save(child, request=request)
    await talk.ask(thread="t3", run="r3")

    assert ["read_widget" in offered for offered in talk.offered] == [True, True, True]
    assert ["update_widget" in offered for offered in talk.offered] == [True, False, False]


@pytest.mark.parametrize("held_by", ["toolset", "registry", "page", "both"])
async def test_a_tool_the_host_or_the_page_already_calls_by_the_name_keeps_it(held_by: str) -> None:
    ana, orders, registry = await person("ana"), Orders(), ToolRegistry()
    widget, posted = await saved(ana), {}

    def update_widget() -> str:
        """The host's own."""
        return "host"

    if held_by in ("toolset", "both"):
        orders.toolset.add_function(update_widget)
    if held_by == "both":
        orders.toolset.add_function(update_widget, name="read_widget")
    if held_by == "registry":
        tool(registry)(update_widget)
    if held_by == "page":
        posted = {"tools": [{"name": "update_widget", "description": "", "parameters": {}}]}
    talk = Chat(ana, widget, orders=orders, registry=registry)

    await talk.ask(**posted)

    assert talk.offered[0].count("update_widget") == 1
    assert talk.offered[0].count("read_widget") == 1


async def test_a_hosts_own_read_widget_leaves_the_update_offered() -> None:
    ana, orders = await person("ana"), Orders()
    orders.toolset.add_function(lambda: "host", name="read_widget")
    talk = Chat(ana, await saved(ana), orders=orders)

    await talk.ask()

    assert talk.offered[0].count("read_widget") == talk.offered[0].count("update_widget") == 1


async def test_the_description_gives_the_steps_in_order_and_says_what_is_final() -> None:
    ana, described = await person("ana"), []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        described.extend(t.description for t in info.function_tools if t.name == "update_widget")
        yield "Here it is."

    talk = Chat(ana, await saved(ana))
    talk.server = serve(model=FunctionModel(stream_function=stream))
    await talk.ask()

    (text,) = described
    order = ["Read the widget", "Call the data tools", "marks `bound`", "render_a2ui", "Call this,"]
    assert [text.index(step) for step in order] == sorted(text.index(step) for step in order)
    assert "The update is final" in text
    assert "Posted" not in text
