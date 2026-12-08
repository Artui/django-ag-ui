from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from django_ag_ui.agent.place_route_id import place_route_id


def _input(*entries: tuple[str, str]) -> Any:
    context = [SimpleNamespace(description=d, value=v) for d, v in entries]
    return SimpleNamespace(context=context)


@pytest.mark.parametrize(
    ("entries", "route"),
    [
        ((("place", json.dumps({"label": "W", "route_id": "week"})),), "week"),
        ((("other", "{}"), ("place", json.dumps({"route_id": "a.b"}))), "a.b"),
        ((("place", json.dumps({"label": "W"})),), None),
        ((("place", json.dumps({"route_id": ""})),), None),
        ((("place", json.dumps({"route_id": 3})),), None),
        ((("place", json.dumps(["week"])),), None),
        ((("place", "not json"),), None),
        ((), None),
    ],
    ids=[
        "claimed",
        "after-another",
        "none",
        "empty",
        "not-a-string",
        "not-an-object",
        "unreadable",
        "no-place",
    ],
)
def test_the_route_is_the_place_entrys_route_id(
    entries: tuple[tuple[str, str], ...], route: str | None
) -> None:
    assert place_route_id(_input(*entries)) == route
