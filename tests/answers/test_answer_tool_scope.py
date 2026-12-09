from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from types import MappingProxyType
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, StreamingHttpResponse
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import RunContext
from pydantic_ai.toolsets import FunctionToolset

from django_ag_ui import AnswerSkill, AnswersServer, AnswerSubject
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.answers import test_shared_answers as shared
from tests.answers.test_answers_server import _calling, _drain, _request, _route, _Subjects

_HINTED = {"annotations": {"readOnlyHint": True}}
_UNHINTED = {"annotations": {"readOnlyHint": False}}


class _Offered:
    """Answers at once, noting the tool names each model call was offered."""

    def __init__(self) -> None:
        self.offered: list[list[str]] = []

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
            self.offered.append(sorted(tool.name for tool in info.function_tools))
            yield "answer"

        return FunctionModel(stream_function=stream_fn)


def _toolset(**tools: dict[str, Any] | None) -> FunctionToolset[Any]:
    toolset: FunctionToolset[Any] = FunctionToolset()
    for name, metadata in tools.items():
        toolset.add_function(_returns(name), name=name, metadata=metadata)
    return toolset


def _returns(value: str) -> Any:
    def tool() -> str:
        return value

    return tool


def _mount_tools() -> FunctionToolset[Any]:
    return _toolset(lookup=None, find=None, write_it=None, hinted=_HINTED)


def _server(model: Any, skills: list[AnswerSkill], **kwargs: Any) -> AnswersServer:
    kwargs.setdefault("config", build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300))
    return AnswersServer(
        ToolRegistry(),
        skills=skills,
        model=model,
        csrf_exempt=True,
        conversation_store=DefaultConversationStore(),
        run_store=DefaultRunStore(),
        **kwargs,
    )


def _skill(name: str, **kwargs: Any) -> AnswerSkill:
    return AnswerSkill(name, "Explain {label}.", _Subjects(), **kwargs)


async def _run(server: AnswersServer, skill: str) -> str:
    request = _request("POST", f"/answers/{skill}/", 1, {"subject": "42"})
    response = await _route(server, "answer")(request, skill=skill)
    return await asyncio.wait_for(_drain(response), timeout=10)


async def _offered(skills: list[AnswerSkill], **kwargs: Any) -> list[list[str]]:
    model = _Offered()
    server = _server(model.model(), skills, **kwargs)
    for skill in skills:
        await _run(server, skill.name)
    return model.offered


@pytest.mark.django_db(transaction=True)
async def test_two_skills_on_one_mount_see_different_tool_sets() -> None:
    skills = [
        _skill("brief", tools=["lookup"]),
        _skill("deep", tools=["find", "hinted"]),
        _skill("own", toolsets=[_toolset(notes=_HINTED)]),
        _skill("all"),
    ]

    offered = await _offered(skills, toolsets=[_mount_tools()], read_only_tools=["lookup", "find"])

    assert offered == [
        ["lookup"],
        ["find", "hinted"],
        ["find", "hinted", "lookup", "notes"],
        ["find", "hinted", "lookup"],
    ]


@pytest.mark.django_db(transaction=True)
async def test_a_skills_tools_never_exceed_the_mount_read_only_set() -> None:
    skills = [
        _skill("named", tools=["lookup", "write_it", "absent"]),
        _skill("none", tools=[]),
        _skill("own", toolsets=[_toolset(scribble=_UNHINTED, plain=None, notes=_HINTED)]),
    ]

    offered = await _offered(skills, toolsets=[_mount_tools()], read_only_tools=["lookup"])

    assert offered == [["lookup"], [], ["hinted", "lookup", "notes"]]


@pytest.mark.django_db(transaction=True)
async def test_a_skills_own_toolset_tool_is_kept_by_the_mounts_read_only_tools_name() -> None:
    skills = [_skill("own", toolsets=[_toolset(plain=None)], tools=["plain"])]

    offered = await _offered(skills, read_only_tools=["plain"])

    assert offered == [["plain"]]


@pytest.mark.django_db(transaction=True)
async def test_narrowing_keeps_the_context_tool_that_carries_the_subject() -> None:
    subjects = _Subjects()
    subjects.context = "kickoff at noon"
    config = build_ag_ui_config(
        heartbeat_seconds=0,
        run_timeout_seconds=300,
        run_context=RunContextConfig(
            client_context=True, attachment_manifest=False, max_chars=20000, delivery="tool"
        ),
    )
    skill = AnswerSkill("none", "Explain {label}.", subjects, tools=[])

    offered = await _offered([skill], toolsets=[_mount_tools()], config=config)

    assert offered == [["get_client_context"]]


@pytest.mark.django_db(transaction=True)
async def test_a_shared_skills_tools_and_toolsets_stay_read_only_hint_only() -> None:
    model = _Offered()
    own = _toolset(notes=_HINTED, named=None)
    skill = shared._skill(tools=["hinted", "lookup", "notes", "named"], toolsets=[own])
    server = shared._server(
        model.model(), skill, toolsets=[_mount_tools()], read_only_tools=["lookup", "named"]
    )

    response = await shared._post(server)
    await asyncio.wait_for(_drain(response), timeout=10)

    assert model.offered == [["hinted", "notes"]]


def test_a_shared_skill_refuses_its_own_tool_named_like_the_context_tool() -> None:
    own = _toolset(get_client_context=None)
    with pytest.raises(ImproperlyConfigured, match="get_client_context"):
        shared._server(shared._Model(), shared._skill(toolsets=[own]))
    shared._server(shared._Model(), shared._skill(shared_subject=None, toolsets=[own]))


def test_a_skill_takes_any_iterable_of_names_and_toolsets() -> None:
    toolset = _toolset(notes=_HINTED)

    skill = _skill("s", tools=(name for name in ["a", "b"]), toolsets=[toolset])

    assert (skill.tools, skill.toolsets) == (frozenset({"a", "b"}), (toolset,))
    assert (_skill("t").tools, _skill("t").toolsets) == (None, ())


class _SubjectSeen:
    """A read-only tool that notes the ``answer_subject`` its run's deps carry."""

    def __init__(self) -> None:
        self.subjects: list[Any] = []

    def toolset(self) -> FunctionToolset[Any]:
        def look(ctx: RunContext[AgentDeps], a: int) -> str:
            self.subjects.append(ctx.deps.call_context.get("answer_subject"))
            return "looked"

        toolset: FunctionToolset[Any] = FunctionToolset()
        toolset.add_function(look, name="look", metadata=_HINTED)
        return toolset


@pytest.mark.django_db(transaction=True)
async def test_a_per_principal_runs_deps_carry_the_resolved_subject() -> None:
    seen, subjects = _SubjectSeen(), _Subjects()
    subjects.context = "kickoff"
    skill = AnswerSkill("explain", "Explain {label}.", subjects)
    server = _server(_calling("look", []), [skill], toolsets=[seen.toolset()])

    await _run(server, "explain")

    assert seen.subjects == [AnswerSubject("Event 42", "v1", "kickoff")]


@pytest.mark.django_db(transaction=True)
async def test_a_shared_runs_deps_carry_the_shared_subject_not_the_readers() -> None:
    seen = _SubjectSeen()
    server = shared._server(_calling("look", []), toolsets=[seen.toolset()])

    response = await shared._post(server)
    await asyncio.wait_for(_drain(response), timeout=10)

    assert seen.subjects == [AnswerSubject("Public 42", "v1", "the agenda", id="event:42")]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("is_shared", [False, True])
async def test_a_deps_factorys_deps_carry_the_subject(is_shared: bool) -> None:
    seen = _SubjectSeen()

    def deps(request: HttpRequest) -> AgentDeps:
        return AgentDeps(user=request.user, call_context={"built": json.loads(request.body)})

    skill = shared._skill() if is_shared else shared._skill(shared_subject=None)
    server = shared._server(
        _calling("look", []), skill, toolsets=[seen.toolset()], deps_factory=deps
    )

    response = await shared._post(server)
    await asyncio.wait_for(_drain(response), timeout=10)

    label = "Public 42" if is_shared else "private 1"
    assert [subject.label for subject in seen.subjects] == [label]


@pytest.mark.django_db(transaction=True)
async def test_a_deps_factory_without_call_context_runs_without_the_subject() -> None:
    seen: list[Any] = []

    class _Own:
        user = None

    def look(ctx: RunContext[Any], a: int) -> str:
        seen.append(ctx.deps)
        return "looked"

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(look, name="look", metadata=_HINTED)
    server = _server(
        _calling("look", []),
        [_skill("explain")],
        toolsets=[toolset],
        deps_factory=lambda request: _Own(),
    )

    await _run(server, "explain")

    assert isinstance(seen[0], _Own)
    assert not hasattr(seen[0], "call_context")


async def _key_after_run(skill: AnswerSkill, stores: tuple[Any, Any]) -> tuple[int, str]:
    conversations, runs = stores
    server = AnswersServer(
        ToolRegistry(),
        skills=[skill],
        model=_Offered().model(),
        csrf_exempt=True,
        conversation_store=conversations,
        run_store=runs,
        toolsets=[_mount_tools()],
        config=build_ag_ui_config(heartbeat_seconds=0, run_timeout_seconds=300),
    )
    get = _request("GET", f"/answers/{skill.name}/?subject=42", 1)
    before = (await _route(server, "answer")(get, skill=skill.name)).status_code
    post = _request("POST", f"/answers/{skill.name}/", 1, {"subject": "42"})
    response = await _route(server, "answer")(post, skill=skill.name)
    if isinstance(response, StreamingHttpResponse):
        await asyncio.wait_for(_drain(response), timeout=10)
    after = await _route(server, "answer")(get, skill=skill.name)
    return before, json.loads(after.content)["thread_id"]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param({"tools": ["lookup"]}, {"tools": ["lookup", "find"]}, id="tools"),
        pytest.param({}, {"tools": ["lookup"]}, id="tools-set"),
        pytest.param(
            {"toolsets": [_toolset(peek=_HINTED)]},
            {"toolsets": [_toolset(peek=_HINTED, poke=_HINTED)]},
            id="toolsets",
        ),
    ],
)
async def test_a_changed_skill_tool_scope_makes_a_new_answer(
    first: dict[str, Any], second: dict[str, Any]
) -> None:
    stores = (DefaultConversationStore(), DefaultRunStore())

    _, before = await _key_after_run(_skill("explain", **first), stores)
    status, after = await _key_after_run(_skill("explain", **second), stores)

    assert (status, after != before) == (404, True)


@pytest.mark.django_db(transaction=True)
async def test_the_same_tool_scope_in_another_order_keeps_its_answer() -> None:
    stores = (DefaultConversationStore(), DefaultRunStore())

    _, before = await _key_after_run(_skill("explain", tools=["lookup", "find"]), stores)
    status, after = await _key_after_run(_skill("explain", tools=["find", "lookup"]), stores)

    assert (status, after) == (200, before)


class _Opaque:
    """A toolset with no id and no ``tools`` mapping."""


def test_the_revision_tells_toolsets_apart_by_id_then_names_then_type() -> None:
    named: FunctionToolset[Any] = FunctionToolset(id="a")
    other: FunctionToolset[Any] = FunctionToolset(id="b")

    def revision(*toolsets: Any) -> str:
        return _skill("explain", toolsets=toolsets).revision_for()

    assert revision(named) != revision(other)
    assert revision(_Opaque()) == revision(_Opaque())
    assert revision(_Opaque()) != revision(_toolset())


@pytest.mark.django_db(transaction=True)
async def test_a_deps_factory_with_a_read_only_call_context_runs_without_the_subject() -> None:
    seen: list[Any] = []

    def look(ctx: RunContext[AgentDeps], a: int) -> str:
        seen.append(dict(ctx.deps.call_context))
        return "looked"

    toolset: FunctionToolset[Any] = FunctionToolset()
    toolset.add_function(look, name="look", metadata=_HINTED)
    frozen = MappingProxyType({"tenant": "t1"})
    server = _server(
        _calling("look", []),
        [_skill("explain")],
        toolsets=[toolset],
        deps_factory=lambda request: AgentDeps(user=request.user, call_context=frozen),
    )

    await _run(server, "explain")

    assert seen == [{"tenant": "t1"}]


def test_a_skill_naming_its_tools_as_one_string_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="tools must list names"):
        _skill("explain", tools="lookup")


_SEEDED_REVISION = """
from django_ag_ui.answers.types.answer_skill import AnswerSkill

skill = AnswerSkill("e", "x {label}", lambda request, subject_id: None, tools=list("abcdefgh"))
print(skill.revision_for())
"""


def test_the_revision_of_a_tool_scope_is_the_same_in_every_process() -> None:
    revisions = set()
    for seed in ("1", "2", "3", "4"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        ran = subprocess.run(
            [sys.executable, "-c", _SEEDED_REVISION], env=env, capture_output=True, text=True
        )
        revisions.add(ran.stdout.strip())

    assert len(revisions) == 1 and "" not in revisions


class _OtherOpaque:
    """Another toolset with no id and no ``tools`` mapping."""


def test_the_revision_orders_a_toolsets_names_and_tells_opaque_types_apart() -> None:
    def revision(*toolsets: Any) -> str:
        return _skill("explain", toolsets=toolsets).revision_for()

    assert revision(_toolset(a=_HINTED, b=_HINTED)) == revision(_toolset(b=_HINTED, a=_HINTED))
    assert revision(_Opaque()) != revision(_OtherOpaque())
