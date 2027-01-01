from __future__ import annotations

import json
from typing import Any

import pytest
from django_spec_agents.connectors import ApprovedTool

from django_ag_ui.connectors import CONNECTOR_FIELD
from tests.connectorapp.models import TenantConnectorPolicy
from tests.connectors.test_connector_always_allow_hint import _Page, _page, _sent, _Server

pytestmark = pytest.mark.django_db(transaction=True)


class _ByName(TenantConnectorPolicy):
    """Reading tools only, as far as a tool's name can say: by what was approved before."""

    def __init__(self, *, unavailable: str | None = None) -> None:
        self.unavailable = unavailable
        self.names: list[str] = []

    def unavailable_reason(self, request: Any, connector: Any) -> str | None:
        return self.unavailable

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        self.names.append(tool_name)
        approved = connector.get_approved_tools()
        return any(tool.name == tool_name and tool.read_only is True for tool in approved)


class _ByTool(_ByName):
    """Reading tools only, by the tool itself; it records each one, and the connector as shown."""

    def __init__(self, *, unavailable: str | None = None) -> None:
        super().__init__(unavailable=unavailable)
        self.tools: list[ApprovedTool] = []
        self.shown: list[tuple[str, tuple[ApprovedTool, ...]]] = []

    def can_always_allow_tool(self, request: Any, connector: Any, tool: ApprovedTool) -> bool:
        self.tools.append(tool)
        self.shown.append((connector.name, connector.get_approved_tools()))
        return tool.read_only is True


async def _listed(page: _Page) -> dict[str, dict[str, Any]]:
    response = await page.editor("post", {}, str(page.row.pk), "test")
    return {tool["name"]: tool for tool in json.loads(response.content)["tools"]}


async def _stored(page: _Page) -> tuple[Any, ...]:
    await page.row.arefresh_from_db()
    row = page.row
    return row.name, row.approved_tools, row.allowed_tools, row.always_allowed_tools


async def _refused(page: _Page, tools: list[dict[str, Any]], name: str) -> bool:
    """Whether the save was refused for `name`, with nothing of it stored."""
    before = await _stored(page)
    body = {"name": "Renamed", "tools": tools}
    response = await page.editor("put", body, str(page.row.pk))
    answer = {"error": f"You may not always allow {name}.", "field": "tools"}
    refused = (response.status_code, json.loads(response.content)) == (403, answer)
    return refused and await _stored(page) == before


async def test_a_first_review_offers_always_allow_for_the_tools_that_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _Server(monkeypatch, search=True, send=False)
    page = await _page(policy=_ByTool())
    listed = await _listed(page)
    offered = {name: (tool["status"], tool["canAlwaysAllow"]) for name, tool in listed.items()}
    assert offered == {"search": ("new", True), "send": ("new", False)}


@pytest.mark.parametrize("sent", [{"viewUri": None}, {}], ids=["tools screen", "card"])
async def test_a_first_save_may_always_allow_a_tool_that_reads(
    monkeypatch: pytest.MonkeyPatch, sent: dict[str, Any]
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(policy=_ByTool())
    response = await page.save([_sent(server.approved("search"), always=True, **sent)])
    assert response.status_code == 200
    assert await page.hints() == {"search": True}
    assert page.row.always_allowed_tools == ["search"]


async def test_a_tool_approved_as_reading_that_now_writes_is_not_offered_always_allow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",), policy=_ByTool())
    server.tools["search"] = False
    tool = (await _listed(page))["search"]
    assert (tool["status"], tool["canAlwaysAllow"]) == ("approved", False)


@pytest.mark.parametrize("sent", [{"viewUri": None}, {}], ids=["tools screen", "card"])
@pytest.mark.parametrize("held", [None, True, False], ids=["new", "held reading", "held writing"])
async def test_always_allowing_a_tool_that_writes_is_403_and_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, held: bool | None, sent: dict[str, Any]
) -> None:
    """Held as reading, it began to write after the person's listing: the save asks again."""
    server = _Server(monkeypatch, search=True, send=False)
    approved = [] if held is None else [server.approved("send", read_only=held)]
    page = await _page(*approved, policy=_ByTool())
    tools = [
        _sent(server.approved("search"), always=True),
        _sent(server.approved("send"), always=True, **sent),
    ]
    assert await _refused(page, tools, "send")


@pytest.mark.parametrize("sent", [{"viewUri": None}, {"newAlwaysAllow": True}])
async def test_a_save_that_renews_a_standing_yes_judges_what_the_server_says_now(
    monkeypatch: pytest.MonkeyPatch, sent: dict[str, Any]
) -> None:
    server = _Server(monkeypatch, search=True)
    page = await _page(server.approved("search"), always=("search",), policy=_ByTool())
    server.tools["search"] = False
    assert await _refused(page, [_sent(server.approved("search"), always=True, **sent)], "search")


async def test_a_standing_yes_with_no_hint_is_renewed_where_the_test_offers_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    held = server.approved("search", read_only=None)
    page = await _page(held, always=("search",), policy=_ByTool())
    assert (await _listed(page))["search"]["canAlwaysAllow"] is True
    assert (await page.save([_sent(held, always=True, viewUri=None)])).status_code == 200
    assert await page.hints() == {"search": True}


async def test_a_save_of_standing_yeses_asks_no_server_and_judges_the_stored_entries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, find=True)
    policy = _ByTool(unavailable="The plan has ended.")
    held = [server.approved("search"), server.approved("find")]
    page = await _page(*held, always=("search", "find"), policy=policy)
    server.tools.update(search=False)
    tools = [_sent(held[0], always=True), _sent(held[1])]
    assert (await page.save(tools)).status_code == 200
    assert server.heard == []
    assert [(tool.name, tool.read_only) for tool in policy.tools] == [("search", True)]
    assert await page.hints() == {"search": True, "find": True}
    assert page.row.always_allowed_tools == ["search"]


async def test_a_standing_yes_the_policy_no_longer_admits_is_403_and_asks_no_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, send=False)
    page = await _page(server.approved("send"), always=("send",), policy=_ByTool())
    assert await _refused(page, [_sent(server.approved("send"), always=True)], "send")
    assert server.heard == []


async def test_beside_a_new_yes_a_standing_one_is_still_judged_by_its_stored_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, find=True)
    server.views["find"] = "ui://linear/find"
    policy = _ByTool()
    page = await _page(server.approved("search"), always=("search",), policy=policy)
    server.tools["search"] = False
    tools = [_sent(server.approved(name), always=True) for name in ("search", "find")]
    assert (await page.save(tools)).status_code == 200
    asked = [(tool.name, tool.read_only, tool.view_uri) for tool in policy.tools]
    assert asked == [("search", True, None), ("find", True, "ui://linear/find")]
    assert await page.hints() == {"search": True, "find": True}


async def test_the_save_shows_the_policy_the_connector_as_it_is_stored(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True)
    policy = _ByTool()
    page = await _page(policy=policy)
    tools = [_sent(server.approved("search"), always=True)]
    body = {"name": "Renamed", "tools": tools}
    assert (await page.editor("put", body, str(page.row.pk))).status_code == 200
    assert policy.shown == [("Linear", ())]


async def test_a_connector_that_may_not_be_used_is_409_before_the_policy_is_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, send=False)
    policy = _ByTool(unavailable="The plan has ended.")
    page = await _page(policy=policy)
    response = await page.save([_sent(server.approved("send"), always=True)])
    answer = (response.status_code, json.loads(response.content))
    assert answer == (409, {"error": "The plan has ended."})
    assert (policy.tools, server.heard) == ([], [])


async def test_a_policy_without_the_method_is_asked_by_name_before_anything_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, send=False)
    policy = _ByName(unavailable="The plan has ended.")
    page = await _page(server.approved("search"), policy=policy)
    tools = [_sent(server.approved(name), always=True) for name in ("search", "send")]
    assert await _refused(page, tools, "send")
    assert (policy.names, server.heard) == (["search", "send"], [])


async def test_a_policy_without_the_method_is_asked_once_for_each_yes_of_a_save(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = _Server(monkeypatch, search=True, send=False)
    policy = _ByName()
    page = await _page(server.approved("search"), server.approved("send"), policy=policy)
    assert (await page.always_allow("search")).status_code == 200
    assert policy.names == ["search"]


@pytest.mark.parametrize(
    ("held", "reads"), [(True, False), (None, True)], ids=["began to write", "no hint stored"]
)
async def test_a_parked_call_says_whether_the_tool_as_listed_now_may_be_always_allowed(
    monkeypatch: pytest.MonkeyPatch, held: bool | None, reads: bool
) -> None:
    server = _Server(monkeypatch, search=reads)
    server.views["search"] = "ui://linear/search"
    policy = _ByTool()
    page = await _page(server.approved("search", read_only=held, view_uri=None), policy=policy)
    (interrupt,) = await page.parked("search")
    assert interrupt["metadata"][CONNECTOR_FIELD]["canAlwaysAllow"] is reads
    (asked,) = policy.tools
    live = server.approved("search")
    assert (asked, asked.read_only, asked.view_uri) == (live, reads, "ui://linear/search")
    assert policy.names == []


class _ToolOnly(_ByTool):
    """By name it admits nothing, so a yes can only be the other method's."""

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        return False


class _NameOnly(_ByTool):
    """By name it admits everything, so a no can only be the other method's."""

    def can_always_allow(self, request: Any, connector: Any, tool_name: str) -> bool:
        return True


@pytest.mark.parametrize(
    ("policy", "held", "outcome"), [(_ToolOnly, True, "ran"), (_NameOnly, False, "asked")]
)
async def test_a_run_honours_an_always_allow_by_the_policys_answer_about_the_tool(
    monkeypatch: pytest.MonkeyPatch, policy: Any, held: bool, outcome: str
) -> None:
    server = _Server(monkeypatch, search=held)
    page = await _page(server.approved("search"), always=("search",), policy=policy())
    assert await page.run("search") == outcome
