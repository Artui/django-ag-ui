from __future__ import annotations

import pathlib
import re
from typing import Any

import pytest

from django_ag_ui import AGUIServer, ToolRegistry

_PAGE = pathlib.Path(__file__).parents[2] / "docs" / "compaction.md"
_EXAMPLES = re.findall(r"^```python[^\n]*\n(.*?)^```", _PAGE.read_text(), re.S | re.M)


def test_the_page_has_examples() -> None:
    assert len(_EXAMPLES) >= 4


@pytest.mark.parametrize("example", _EXAMPLES, ids=range(len(_EXAMPLES)))
def test_every_example_builds_a_server(
    example: str, monkeypatch: pytest.MonkeyPatch, settings: Any
) -> None:
    # The snippet checker only binds signatures, and a strategy refuses a field in its constructor.
    settings.DJANGO_AG_UI = {"MODEL": "test"}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unused")
    namespace = {"AGUIServer": AGUIServer, "registry": ToolRegistry()}
    exec(compile(example, str(_PAGE), "exec"), namespace)  # noqa: S102
    assert isinstance(namespace["server"], AGUIServer)
