from __future__ import annotations

import pytest
from django_spec_agents.widgets.recipe import parse_recipe

from django_ag_ui.widgets.utils import lost_paths
from tests.widgetapp.models import Widget
from tests.widgetapp.people import TOTAL, reads, recipe


@pytest.mark.parametrize(
    ("bound", "frozen", "lost"),
    [
        ("/a", "/a", ["/a"]),
        ("/a", "/a/b", ["/a"]),
        ("/a/b", "/a", ["/a/b"]),
        ("/a", "", ["/a"]),
        ("/a", "/ab", []),
        ("/a/b", "/a/c", []),
    ],
)
def test_a_path_is_lost_with_one_inside_it_or_around_it(
    bound: str, frozen: str, lost: list[str]
) -> None:
    old = Widget(mode="live", recipe=recipe(reads("c1"), paths={bound: (["c1"], TOTAL)}))
    new = parse_recipe(recipe(paths={}, frozen=(frozen,)))

    assert lost_paths(old, new) == lost
