from __future__ import annotations

from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.test import TestModel

from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.run_context_config import RunContextConfig
from tests.mentions.people import People


def _mount(*sources: Any, **kwargs: Any) -> AGUIServer:
    options = {"csrf_exempt": True, "mentions": sources} | kwargs
    return AGUIServer(ToolRegistry(), model=TestModel(), **options)


def _teams(**fields: Any) -> Any:
    options = {"name": "teams", "trigger": "+", "kinds": ("team",)} | fields
    return People(kind="team").source(**options)


@pytest.mark.parametrize(
    "trigger",
    ["", "@@", "a", "\u00e9", "7", "\u0663", " ", "\n", "\u00a0", "\ufeff", "/"],
    ids=[
        "empty",
        "two characters",
        "a letter",
        "a letter outside ascii",
        "a digit",
        "a digit outside ascii",
        "a space",
        "a newline",
        "a no-break space",
        "a byte order mark",
        "the skills slash",
    ],
)
def test_a_trigger_the_contract_forbids_is_refused(trigger: str) -> None:
    with pytest.raises(ImproperlyConfigured, match="'people'.*trigger.*one character"):
        _mount(People().source(trigger=trigger))


@pytest.mark.parametrize("trigger", ["@", "#", "+", "!", "_", "\u20ac"])
def test_a_trigger_the_contract_allows_is_served(trigger: str) -> None:
    assert "mentions" in _mount(People().source(trigger=trigger)).routes()


def test_two_sources_with_one_trigger_are_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="two sources share the trigger '@'"):
        _mount(People().source(), _teams(trigger="@"))


def test_two_sources_with_one_name_are_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="two sources share the name 'people'"):
        _mount(People().source(), _teams(name="people"))


def test_two_sources_with_one_kind_are_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="two sources share the kind 'person'"):
        _mount(People().source(), _teams(kinds=("team", "person")))


def test_a_source_with_no_name_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="needs a name"):
        _mount(People().source(name=""))


@pytest.mark.parametrize("kinds", [(), "person"], ids=["none", "a bare string"])
def test_a_source_whose_kinds_are_no_collection_of_kinds_is_refused(kinds: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="'people'.*kinds"):
        _mount(People().source(kinds=kinds))


def test_a_dotted_path_is_refused() -> None:
    with pytest.raises(ImproperlyConfigured, match="mentions="):
        _mount("myproject.mentions.people")


def test_a_mount_that_delivers_no_context_cannot_promise_mentions() -> None:
    silent = RunContextConfig(client_context=True, attachment_manifest=True, max_chars=0)

    with pytest.raises(ImproperlyConfigured, match="MAX_CHARS"):
        _mount(People().source(), config=build_ag_ui_config(run_context=silent))
    assert "mentions" not in _mount(config=build_ag_ui_config(run_context=silent)).routes()


def test_without_sources_there_is_no_route_and_no_surface() -> None:
    bare = _mount(config=build_ag_ui_config())

    assert "mentions" not in bare.routes()
    assert "mentions" not in bare.capabilities_document()["surfaces"]


def test_with_a_source_the_capabilities_document_names_the_surface() -> None:
    assert _mount(People().source()).capabilities_document()["surfaces"][-1] == "mentions"
