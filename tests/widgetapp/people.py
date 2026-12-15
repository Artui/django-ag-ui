from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from asgiref.sync import sync_to_async
from django.contrib.auth.models import User
from django.http import HttpResponseBase
from django.test import AsyncRequestFactory
from django.urls.resolvers import RegexPattern, URLResolver
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.widgets.actions.types.action_binding import ActionBinding
from django_spec_agents.widgets.actions.utils import dump_binding
from django_spec_agents.widgets.recipe import RecipeEvaluator
from jsonschema import Draft202012Validator
from pydantic_ai import RunContext
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.constants import A2UI_SCHEMA_CONTEXT_DESCRIPTION
from django_ag_ui.widgets import WidgetMount
from tests.widgetapp.models import Widget, WidgetPin

_FIXTURES = Path(__file__).parent.parent / "fixtures"
SCHEMA = json.loads((_FIXTURES / "contract/widgets.schema.json").read_text())
_CATALOG = json.loads((_FIXTURES / "a2ui_middleware/basic_catalog_1_0.json").read_text())
EVALUATOR = RecipeEvaluator()
READ = {"annotations": {"readOnlyHint": True}}
TOTAL = "$sum([calls.c1.rows.total])"
DATA = {"title": "This month", "total": 30}
SURFACE = {
    "surfaceId": "orders",
    "components": [
        {"id": "root", "component": "Column", "children": ["t"]},
        {"id": "t", "component": "Text", "text": {"@path": "/total"}},
    ],
    "data": DATA,
}


def button(id: str, name: str, context: dict[str, Any]) -> dict[str, Any]:
    action = {"event": {"name": name, "context": context}}
    return {"id": id, "component": "Button", "child": "t", "action": action}


BUTTONS = [
    button("pay", "mark_paid", {"order": 7}),
    button("hide", "archive", {"order": 7}),
]
WITH_BUTTONS = SURFACE | {"components": [*SURFACE["components"], *BUTTONS]}
PAYS = ActionBinding(
    tool="set_status",
    toolset="orders",
    fixed={"status": "paid"},
    context={"order": "/order"},
)


class Orders:
    """The tools of the chat: each viewer's own rows, or the error ``fails`` holds."""

    def __init__(self) -> None:
        self.rows: dict[str, list[int]] = {}
        self.fails: Exception | None = None
        self.called: list[str] = []
        self.written: list[tuple[str, int, str]] = []
        self.toolset: FunctionToolset[AgentDeps] = FunctionToolset(id="orders")
        self.toolset.add_function(self.list_orders, name="list_orders", metadata=READ)
        self.toolset.add_function(self.list_orders, name="sync_orders")
        self.toolset.add_function(self.set_status, name="set_status")
        self.toolset.add_function(self.read_meter, name="read_meter", metadata=READ)

    def list_orders(self, ctx: RunContext[AgentDeps]) -> dict[str, Any]:
        name = ctx.deps.user.username
        self.called.append(name)
        if self.fails is not None:
            raise self.fails
        return {"rows": [{"total": total} for total in self.rows.get(name, [10, 20])]}

    def read_meter(self, ctx: RunContext[AgentDeps], meter: int) -> dict[str, int]:
        return {"reading": 7001 + meter}

    def set_status(
        self, ctx: RunContext[AgentDeps], order: int, status: Literal["open", "paid"]
    ) -> str:
        if self.fails is not None:
            raise self.fails
        self.written.append((ctx.deps.user.username, order, status))
        return "a reply no viewer is sent"


class Compiler:
    """The model that writes recipes: each answer is one draft's paths, or an error."""

    def __init__(self, *answers: dict[str, str] | Exception, binds: Any = None) -> None:
        self.answers = list(answers)
        self.binds = binds
        self.asked = 0
        self.asked_to_bind = 0
        self.model = FunctionModel(self._answer, model_name="compiler")

    async def _answer(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.output_tools[0].name == "bind_actions":
            self.asked_to_bind += 1
            if isinstance(self.binds, Exception):
                raise self.binds
            return ModelResponse([ToolCallPart("bind_actions", {"actions": self.binds})])
        self.asked += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        paths = [
            {"pointer": at, "calls": sorted(set(re.findall(r"c\d+", expr))) or ["c1"], "expr": expr}
            for at, expr in answer.items()
        ]
        draft = {"paths": paths, "parameters": [], "arguments": []}
        return ModelResponse([ToolCallPart("try_recipe", draft)])


def chatting(*calls: tuple[str, dict[str, Any], str]) -> FunctionModel:
    """The chat's model: it makes each call in turn, then answers."""

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> Any:
        last = max(i for i, m in enumerate(messages) if _asks(m))
        made = sum(
            isinstance(part, ToolReturnPart) for m in messages[last + 1 :] for part in m.parts
        )
        if made == len(calls):
            yield "Here it is."
            return
        name, arguments, call_id = calls[made]
        yield {0: DeltaToolCall(name, json.dumps(arguments), tool_call_id=call_id)}

    return FunctionModel(stream_function=stream)


def _asks(message: ModelMessage) -> bool:
    return isinstance(message, ModelRequest) and any(
        part.part_kind == "user-prompt" for part in message.parts
    )


DRAWS = chatting(("list_orders", {}, "call-1"), ("render_a2ui", SURFACE, "draw-1"))


def serve(
    orders: Orders | None = None,
    *,
    model: Any = DRAWS,
    compiler: Any = None,
    mount: dict[str, Any] | None = None,
    **options: Any,
) -> AGUIServer:
    """A mount that serves widgets over ``orders``; the registry is empty."""
    options = {"step_store": DefaultStepStore, "csrf_exempt": True} | options
    config = build_ag_ui_config(a2ui_enabled=True, widget_compiler_model=compiler)
    return AGUIServer(
        options.pop("registry", None) or ToolRegistry(),
        model=model,
        config=options.pop("config", config),
        toolsets=[(orders or Orders()).toolset],
        widgets=WidgetMount(
            **{"model": Widget, "pins": WidgetPin, "evaluator": EVALUATOR, **(mount or {})}
        ),
        **options,
    )


async def send(
    server: AGUIServer,
    user: Any,
    method: str,
    path: str,
    body: Any = None,
    at: str = "",
    **extra: Any,
) -> HttpResponseBase:
    """One request as ``user``, through the mount's own routes, served under ``at``."""
    match = URLResolver(RegexPattern(r"^"), server.urls[0]).resolve(path.partition("?")[0])
    if method in ("post", "put") and "data" not in extra:
        extra = {"data": json.dumps({} if body is None else body)} | extra
        extra = {"content_type": "application/json"} | extra
    request = getattr(AsyncRequestFactory(), method)(f"/{at}{path}", **extra)
    request.user = user
    return await match.func(request, *match.args, **match.kwargs)


async def chat(
    server: AGUIServer, user: Any, *, thread: str = "t1", run: str = "r1", **posted: Any
) -> str:
    """One run of the chat as ``user``, read to its end."""
    entry = {"description": A2UI_SCHEMA_CONTEXT_DESCRIPTION, "value": json.dumps(_CATALOG)}
    body = {
        "threadId": thread,
        "runId": run,
        "state": {},
        "messages": [{"id": f"u-{run}", "role": "user", "content": "How is this month?"}],
        "tools": [],
        "context": [entry],
        "forwardedProps": {},
    }
    response: Any = await send(server, user, "post", "", body | posted)
    frames = "".join([chunk.decode() async for chunk in response.streaming_content])
    assert "RUN_FINISHED" in frames, frames
    return frames


def asking(**changed: Any) -> dict[str, Any]:
    """The body that saves the surface ``DRAWS`` painted."""
    return {
        "threadId": "t1",
        "messageId": "a2ui-surface-draw-1",
        "title": "Orders",
        "scope": "personal",
        "timezone": "Europe/Lisbon",
    } | changed


def read(response: Any, shape: str | None = None) -> Any:
    """The body, checked against ``shape`` of the contract."""
    body = json.loads(response.content)
    if shape is not None:
        schema = {"$ref": f"#/$defs/{shape}", "$defs": SCHEMA["$defs"]}
        Draft202012Validator(schema).validate(body)
    return body


person: Callable[..., Awaitable[User]] = sync_to_async(User.objects.create_user)


def recipe(
    *calls: dict[str, Any], paths: dict[str, tuple[list[str], str]], frozen: tuple[str, ...] = ()
) -> dict[str, Any]:
    return {
        "format": "widget-recipe",
        "version": 1,
        "language": "jsonata-2",
        "timezone": "UTC",
        "calls": list(calls),
        "paths": {at: {"calls": ids, "expr": expr} for at, (ids, expr) in paths.items()},
        "frozen": list(frozen),
    }


def reads(id: str, tool: str = "list_orders", side: str = "server") -> dict[str, Any]:
    return {
        "id": id,
        "tool": tool,
        "toolset": "orders" if side == "server" else None,
        "side": side,
    }


def acts(**bindings: ActionBinding) -> dict[str, Any]:
    """What a stored widget's ``actions`` holds."""
    return {name: dump_binding(binding) for name, binding in bindings.items()}


async def saved(owner: User, data: Any = DATA, **fields: Any) -> Widget:
    """A stored live widget of ``owner``'s, ``/total`` bound and ``/title`` frozen."""
    live = recipe(reads("c1"), paths={"/total": (["c1"], TOTAL)}, frozen=("/title",))
    surface = {"surfaceId": "orders", "catalogId": "cat", "components": BUTTONS}
    operations = [
        {"version": "1.0", "createSurface": surface},
        {"version": "1.0", "updateDataModel": {"surfaceId": "orders", "value": data}},
    ]
    values = {
        "title": "Orders",
        "scope": "personal",
        "mode": "live",
        "catalog_id": "cat",
        "operations": operations,
        "recipe": live,
        "saved_by": owner,
        "owner": owner,
    }
    return await Widget.objects.acreate(**values | fields)


def shown(detail: dict[str, Any]) -> Any:
    """The data a fetched widget's operations draw."""
    return detail["operations"][-1]["updateDataModel"]["value"]
