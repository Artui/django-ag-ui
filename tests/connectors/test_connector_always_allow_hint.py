from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import httpx2
import pytest
from asgiref.sync import sync_to_async
from django.test import RequestFactory
from django_spec_agents.connectors import ApprovedTool, CredentialHolder, snapshot_tool
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel
from pydantic_ai.tools import ToolDefinition

from django_ag_ui.agent.agui_view import DjangoAGUIView
from django_ag_ui.connectors import ConnectorEditorView, ConnectorMount, connector_editor_view
from tests.agent.test_agui_view import _drain
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectorapp.people import FakeFlow, MemoryStore, connector
from tests.connectors.test_connector_runs import _frames
from tests.skillapp.models import Tenant
from tests.skillapp.people import member, request_as

pytestmark = pytest.mark.django_db(transaction=True)


class _Server:
    """An MCP server for the real client; `tools` maps each name to its `readOnlyHint`."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, **tools: bool) -> None:
        self.tools = tools
        self.views: dict[str, str] = {}
        self.app_only: set[str] = set()
        self.schemas: dict[str, Any] = {}
        self.down = False
        self.heard: list[str] = []
        self.called: list[str] = []

        def client(policy: Any) -> httpx2.AsyncClient:
            return httpx2.AsyncClient(transport=httpx2.MockTransport(self._answer))

        for module in ("django_ag_ui.connectors.utils", "django_spec_agents.connectors.utils"):
            monkeypatch.setattr(f"{module}.connector_http_client", client)

    def approved(self, name: str, **changes: Any) -> ApprovedTool:
        """The tool as approved from what the server lists now."""
        listed = self._listed(name)
        definition = ToolDefinition(
            name=name,
            description=listed["description"],
            parameters_json_schema=listed["inputSchema"],
            metadata={"annotations": listed["annotations"], "meta": listed["_meta"]},
        )
        return replace(snapshot_tool(definition), **changes)

    def _listed(self, name: str) -> dict[str, Any]:
        ui: dict[str, Any] = {"visibility": ["app"]} if name in self.app_only else {}
        if name in self.views:
            ui["resourceUri"] = self.views[name]
        return {
            "name": name,
            "description": f"Does {name}.",
            "inputSchema": self.schemas.get(name, {"type": "object"}),
            "annotations": {"readOnlyHint": self.tools[name]},
            "_meta": {"ui": ui},
        }

    def _answer(self, request: Any) -> Any:
        message = json.loads(request.content or b"{}")
        method = message.get("method", request.method)
        self.heard.append(method)
        if self.down:
            return httpx2.Response(503)
        if method == "server/discover":
            return httpx2.Response(400)
        if request.method != "POST":
            return httpx2.Response(405)
        if "id" not in message:
            return httpx2.Response(202)
        result: dict[str, Any] = {"tools": [self._listed(name) for name in self.tools]}
        if method == "initialize":
            result = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "remote", "version": "1"},
            }
        if method == "tools/call":
            self.called.append(message["params"]["name"])
            result = {"content": [{"type": "text", "text": "ran"}]}
        body = {"jsonrpc": "2.0", "id": message["id"], "result": result}
        return httpx2.Response(200, headers={"mcp-session-id": "s"}, json=body)


class _Page:
    """A signed-in member's page: its editor requests and its runs, on one mount."""

    def __init__(self, user: Any, row: Any, *, signed_in: bool = True, policy: Any = None) -> None:
        self.user, self.row = user, row
        store = MemoryStore()
        if signed_in:
            store.held[(row.pk, user.pk)] = "token"
        self.mount = ConnectorMount(policy or TenantConnectorPolicy(), store, FakeFlow())

    async def editor(self, method: str, body: Any = None, *path: str) -> Any:
        view = ConnectorEditorView(self.mount, csrf_exempt=False)
        return await view(request_as(self.user, method, body), *path)

    async def always_allow(self, name: str, **marked: bool) -> Any:
        """The approval card's save: the listed entry sent back whole, with no `viewUri`."""
        (entry,) = json.loads((await self.editor("get")).content)["connectors"]
        tools = [
            {
                "name": tool["name"],
                "schemaHash": tool["schemaHash"],
                "allowed": tool["name"] in entry["allowedTools"],
                "alwaysAllowed": tool["name"] in (name, *entry["alwaysAllowedTools"]),
                **(marked if tool["name"] == name else {}),
            }
            for tool in entry["approvedTools"]
        ]
        return await self.save(tools)

    async def save(self, tools: list[dict[str, Any]]) -> Any:
        return await self.editor("put", {"name": "Linear", "tools": tools}, str(self.row.pk))

    async def run(self, name: str) -> str:
        """`asked` when the run ended on an approval, `ran` when the call was made."""
        return "asked" if await self.parked(name) else "ran"

    async def parked(self, name: str) -> list[dict[str, Any]]:
        """The interrupts a run that calls `name` ended on."""

        async def stream(messages: list[Any], info: AgentInfo) -> Any:
            if any(isinstance(part, ToolReturnPart) for m in messages for part in m.parts):
                yield "Done."
            else:
                yield {0: DeltaToolCall(name=f"linear__{name}", json_args="{}", tool_call_id="c")}

        view = DjangoAGUIView(
            ToolRegistry(),
            model=FunctionModel(stream_function=stream),
            connectors=self.mount,
            csrf_exempt=False,
        )
        body = {
            "threadId": "t1",
            "runId": "r1",
            "state": {},
            "messages": [{"id": "u1", "role": "user", "content": "go"}],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
        request = RequestFactory().post("/agent/", data=body, content_type="application/json")
        request.user = self.user
        frames = _frames(await _drain(await view(request)))
        finished = next(frame for frame in frames if frame["type"] == "RUN_FINISHED")
        return (finished.get("outcome") or {}).get("interrupts") or []

    async def hints(self) -> dict[str, bool | None]:
        await self.row.arefresh_from_db()
        return {tool.name: tool.read_only for tool in self.row.get_approved_tools()}


async def _page(*approved: ApprovedTool, always: tuple[str, ...] = (), **options: Any) -> _Page:
    acme = await sync_to_async(Tenant.objects.create)(name="acme")
    ann = await sync_to_async(member)("ann", acme)
    row = await sync_to_async(connector)(acme, "Linear", ann)
    row.set_approved_tools(approved)
    row.allowed_tools = [tool.name for tool in approved]
    row.always_allowed_tools = list(always)
    await row.asave()
    return _Page(ann, row, **options)


def _sent(tool: ApprovedTool, *, always: bool = False, **more: Any) -> dict[str, Any]:
    return {
        "name": tool.name,
        "schemaHash": tool.schema_hash,
        "allowed": True,
        "alwaysAllowed": always,
        **more,
    }


async def test_always_allow_on_the_card_of_a_tool_that_began_to_write_ends_the_question(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"))
    server.tools["search"] = False
    assert await page.run("search") == "asked"
    assert (await page.always_allow("search")).status_code == 200
    assert await page.hints() == {"search": False}
    assert await page.run("search") == "ran"
    assert server.called == ["search"]


@pytest.mark.parametrize("reads", [True, False])
async def test_always_allow_on_the_card_of_an_approval_with_no_hint_stores_the_one_listed_now(
    monkeypatch: pytest.MonkeyPatch, reads: bool
) -> None:
    server = _Server(monkeypatch, search=reads)
    page = await _page(server.approved("search", read_only=None))
    assert await page.run("search") == "asked"
    assert (await page.always_allow("search")).status_code == 200
    assert await page.hints() == {"search": reads}
    assert await page.run("search") == "ran"


async def test_an_always_allow_given_while_a_tool_reads_ends_when_it_begins_to_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search", read_only=None))
    await page.always_allow("search")
    assert await page.run("search") == "ran"
    server.tools["search"] = False
    assert await page.run("search") == "asked"


@pytest.mark.parametrize("reads", [True, False])
async def test_a_save_from_the_tools_screen_stores_the_hint_the_server_listed(
    monkeypatch: pytest.MonkeyPatch, reads: bool
) -> None:
    server = _Server(monkeypatch, search=reads)
    page = await _page(server.approved("search", read_only=not reads))
    response = await page.save([_sent(server.approved("search"), viewUri=None)])
    assert response.status_code == 200
    assert await page.hints() == {"search": reads}


async def test_saving_the_tools_screen_renews_an_always_allow_that_ended(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",))
    server.tools["search"] = False
    assert await page.run("search") == "asked"
    await page.save([_sent(server.approved("search"), always=True, viewUri=None)])
    assert await page.run("search") == "ran"


@pytest.mark.parametrize("held", [True, False, None])
@pytest.mark.parametrize("always", [True, False])
async def test_a_save_with_no_view_uri_and_no_new_yes_keeps_each_hint_and_asks_the_server_nothing(
    monkeypatch: pytest.MonkeyPatch, held: bool | None, always: bool
) -> None:
    server = _Server(monkeypatch, search=held is not True)
    tool = server.approved("search", read_only=held)
    page = await _page(tool, always=("search",))
    assert (await page.save([_sent(tool, always=always)])).status_code == 200
    assert await page.hints() == {"search": held}
    assert server.heard == []


async def test_a_yes_to_one_tool_does_not_renew_the_ended_always_allow_of_another(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, send=True)
    page = await _page(server.approved("search"), server.approved("send"), always=("send",))
    server.tools.update(search=False, send=False)
    assert (await page.always_allow("search")).status_code == 200
    assert await page.hints() == {"search": False, "send": True}
    assert (await page.run("search"), await page.run("send")) == ("ran", "asked")
    assert server.called == ["search"]


async def test_a_marked_yes_renews_the_ended_always_allow_of_that_tool_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, send=True)
    page = await _page(
        server.approved("search"), server.approved("send"), always=("search", "send")
    )
    server.tools.update(search=False, send=False)
    assert await page.run("search") == "asked"
    assert (await page.always_allow("search", newAlwaysAllow=True)).status_code == 200
    assert await page.hints() == {"search": False, "send": True}
    assert (await page.run("search"), await page.run("send")) == ("ran", "asked")
    assert server.called == ["search"]


@pytest.mark.parametrize(
    ("change", "stored"),
    [
        ({"alwaysAllowed": False}, (["search", "send"], [], None)),
        ({"allowed": False}, (["search"], ["send"], None)),
        ({"viewUri": None}, (["search", "send"], ["send"], True)),
    ],
)
async def test_a_tick_that_waited_on_the_server_does_not_undo_a_review_saved_meanwhile(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, Any], stored: tuple[Any, ...]
) -> None:
    server = _Server(monkeypatch, search=True, send=True)
    search, send = server.approved("search"), server.approved("send", read_only=None)
    page = await _page(search, send, always=("send",))
    meanwhile = {**_sent(send, always=True), **change}
    listing = connector_editor_view.list_server_tools

    async def held_up(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(connector_editor_view, "list_server_tools", listing)
        assert (await page.save([_sent(search), meanwhile])).status_code == 200
        return await listing(*args, **kwargs)

    monkeypatch.setattr(connector_editor_view, "list_server_tools", held_up)
    response = await page.always_allow("search")
    assert (response.status_code, json.loads(response.content)["field"]) == (409, "tools")
    hint = (await page.hints())["send"]
    assert (page.row.allowed_tools, page.row.always_allowed_tools, hint) == stored


async def test_always_allow_on_an_agents_own_sign_in_needs_the_persons(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), signed_in=False)
    agent = await sync_to_async(member)("agent", page.row.tenant)
    page.mount.store.held[(page.row.pk, agent.pk)] = "token"
    monkeypatch.setattr(type(page.row), "credential_holder", lambda row: CredentialHolder.AGENT)
    response = await page.always_allow("search")
    assert (response.status_code, json.loads(response.content)["status"]) == (409, "needs_sign_in")
    assert await page.hints() == {"search": True}
    assert server.heard == []


@pytest.mark.parametrize("marked", [{}, {"newAlwaysAllow": False}])
async def test_an_unmarked_yes_to_a_tool_whose_always_allow_ended_leaves_it_asking(
    monkeypatch: pytest.MonkeyPatch, marked: dict[str, bool]
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",))
    server.tools["search"] = False
    assert (await page.always_allow("search", **marked)).status_code == 200
    assert server.heard == []
    assert await page.hints() == {"search": True}
    assert await page.run("search") == "asked"


async def test_a_marked_yes_to_a_tool_the_server_no_longer_lists_is_409_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",))
    server.tools.clear()
    assert (await page.always_allow("search", newAlwaysAllow=True)).status_code == 409
    assert await page.hints() == {"search": True}


async def test_a_yes_to_another_version_of_an_always_allowed_tool_is_a_new_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search", schema_hash="older"), always=("search",))
    assert (await page.save([_sent(server.approved("search"), always=True)])).status_code == 200
    assert await page.hints() == {"search": True}


async def test_a_new_yes_beside_an_echoed_tool_stores_its_hint_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, send=False)
    page = await _page(server.approved("search"), server.approved("send", read_only=None))
    tools = [
        _sent(server.approved("search"), viewUri=None),
        _sent(server.approved("send"), always=True),
    ]
    assert (await page.save(tools)).status_code == 200
    assert await page.hints() == {"search": True, "send": False}


async def test_a_new_yes_approves_no_view(monkeypatch: pytest.MonkeyPatch) -> None:
    server = _Server(monkeypatch, search=True)
    server.views["search"] = "ui://linear/reviewed"
    page = await _page(server.approved("search", read_only=None))
    server.views["search"] = "ui://linear/another"
    assert (await page.always_allow("search")).status_code == 200
    await page.row.arefresh_from_db()
    (saved,) = page.row.get_approved_tools()
    assert (saved.view_uri, saved.read_only) == ("ui://linear/reviewed", True)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda server: server.tools.pop("search"), "no longer listed"),
        (
            lambda server: server.schemas.update(search={"type": "object", "title": "x"}),
            "changed on the server",
        ),
        (lambda server: server.app_only.add("search"), "changed on the server"),
    ],
    ids=["gone", "another schema", "only for a view now"],
)
async def test_a_new_yes_to_a_tool_the_server_lists_otherwise_is_409_and_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, change: Any, message: str
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search", read_only=None))
    change(server)
    response = await page.always_allow("search")
    assert response.status_code == 409
    assert message in json.loads(response.content)["error"]
    assert await page.hints() == {"search": None}
    assert page.row.always_allowed_tools == []


@pytest.mark.parametrize(
    ("signed_in", "status", "kind"), [(True, 502, "unreachable"), (False, 409, "needs_sign_in")]
)
async def test_a_new_yes_whose_hint_cannot_be_read_saves_nothing(
    monkeypatch: pytest.MonkeyPatch, signed_in: bool, status: int, kind: str
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), signed_in=signed_in)
    server.down = True
    response = await page.always_allow("search")
    assert response.status_code == status
    assert json.loads(response.content)["status"] == kind
    assert await page.hints() == {"search": True}
    assert page.row.always_allowed_tools == []


@pytest.mark.parametrize(
    ("held", "reads", "always", "answered"),
    [
        (True, False, True, False),
        (True, True, True, True),
        (False, False, True, True),
        (None, False, True, True),
        (True, True, False, False),
    ],
    ids=["ended", "still reads", "never read", "no hint", "not always allowed"],
)
async def test_the_test_answers_whether_the_always_allow_still_applies(
    monkeypatch: pytest.MonkeyPatch, held: bool | None, reads: bool, always: bool, answered: bool
) -> None:
    server = _Server(monkeypatch, search=reads)
    chosen = ("search",) if always else ()
    page = await _page(server.approved("search", read_only=held), always=chosen)
    response = await page.editor("post", {}, str(page.row.pk), "test")
    (tool,) = json.loads(response.content)["tools"]
    assert (tool["status"], tool["alwaysAllowed"]) == ("approved", answered)


async def test_the_test_answers_for_an_always_allowed_tool_that_is_not_approved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _Server(monkeypatch, search=True)
    page = await _page(always=("search",))
    response = await page.editor("post", {}, str(page.row.pk), "test")
    (tool,) = json.loads(response.content)["tools"]
    assert (tool["status"], tool["alwaysAllowed"]) == ("new", True)
