from __future__ import annotations

import json
import warnings
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_service_specs import SelectorKind, SelectorSpec, SpecRegistry, Unrestricted
from django_spec_agents.registry.tool_registry import ToolRegistry
from django_spec_agents.spec_tools import SpecCapability, SpecToolset
from django_spec_agents.spec_tools.spec_toolset import UndescribedToolWarning
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from tests.authed_request_factory import AuthedRequestFactory


def _list_widgets(user: Any) -> list[Any]:
    """List every widget the caller owns."""
    return []


def _specs() -> dict[str, Any]:
    return {
        "list_widgets": SelectorSpec(
            kind=SelectorKind.LIST, selector=_list_widgets, permissions=[Unrestricted()]
        )
    }


async def _offered_descriptions(**kwargs: Any) -> dict[str, str | None]:
    offered: dict[str, str | None] = {}

    async def stream_fn(messages, info):  # noqa: ANN001, ANN202
        offered.update({tool.name: tool.description for tool in info.function_tools})
        yield "done"

    server = AGUIServer(ToolRegistry(), model=FunctionModel(stream_function=stream_fn), **kwargs)
    patterns, _, _ = server.urls
    endpoint = next(pattern.callback for pattern in patterns if pattern.name == "endpoint")
    body = json.dumps(
        {
            "threadId": "t1",
            "runId": "r1",
            "state": {},
            "messages": [{"id": "u1", "role": "user", "content": "hi"}],
            "tools": [],
            "context": [],
            "forwardedProps": {},
        }
    )
    response = await endpoint(
        AuthedRequestFactory().post("/agent/", data=body, content_type="application/json")
    )
    async for _ in response.streaming_content:
        pass
    return offered


async def test_an_undescribed_spec_gets_no_docstring_description_by_default() -> None:
    with pytest.warns(UndescribedToolWarning):
        offered = await _offered_descriptions(service_specs=_specs())

    assert not offered["list_widgets"]


async def test_the_docstring_becomes_the_description_when_asked_for() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", UndescribedToolWarning)
        offered = await _offered_descriptions(
            service_specs=_specs(), spec_docstring_descriptions=True
        )

    assert offered["list_widgets"] == "List every widget the caller owns."


async def test_a_registry_source_forwards_the_docstring_opt_in() -> None:
    registry = SpecRegistry()
    registry.register("list_widgets", _specs()["list_widgets"])
    with warnings.catch_warnings():
        warnings.simplefilter("error", UndescribedToolWarning)
        offered = await _offered_descriptions(
            service_specs=registry, spec_docstring_descriptions=True
        )

    assert offered["list_widgets"] == "List every widget the caller owns."


@pytest.mark.parametrize("build", [SpecToolset, SpecCapability])
def test_a_pre_built_toolset_with_the_kwarg_is_refused(build: Any) -> None:
    source = build(_specs(), docstring_descriptions=True)

    with pytest.raises(ImproperlyConfigured, match="docstring_descriptions"):
        AGUIServer(
            ToolRegistry(),
            model=TestModel(),
            service_specs=source,
            spec_docstring_descriptions=True,
        )


def test_a_pre_built_toolset_without_the_kwarg_is_attached() -> None:
    source = SpecToolset(_specs(), docstring_descriptions=True)

    server = AGUIServer(ToolRegistry(), model=TestModel(), service_specs=source)

    assert server._spec_capability is not None
