from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.models import infer_model
from pydantic_ai.models.test import TestModel

from tests.agent.test_events_view import _body, _drain, _events, _factory, _route, _server
from tests.agent.test_subagent_task_control import _call
from tests.agent.test_task_controls_view import _model, _said

_DOCS = Path(__file__).parents[2] / "docs"
_DELEGATE = ("delegate_task", {"agent_name": "researcher", "task": "Look."})


def _examples(page: str, name: str) -> list[Any]:
    """Each value the page's Python examples give ``name``, the examples run in order."""
    names: dict[str, Any] = {}
    found = []
    for block in re.findall(r"```python\n(.*?)```", (_DOCS / page).read_text(), re.DOTALL):
        if re.search(rf"^(def {name}\(|{name} = )", block, re.MULTILINE):
            exec(block, names)  # noqa: S102 - the documented code is what is under test
            found.append(names[name])
    return found


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("which", [0, 1])
@pytest.mark.parametrize(
    "page, name, call",
    [
        ("subagents.md", "subagents", _DELEGATE),
        ("code-mode.md", "code_mode", ("run_code", {"code": "1 + 1"})),
    ],
)
async def test_a_documented_capability_runs_through_a_mounted_server(
    page: str, name: str, call: tuple[str, dict[str, Any]], which: int, monkeypatch: Any
) -> None:
    monkeypatch.setattr(
        "pydantic_ai.models.infer_model",
        lambda model, *args, **kwargs: (
            TestModel() if isinstance(model, str) else infer_model(model, *args, **kwargs)
        ),
    )
    examples = _examples(page, name)
    server = _server(
        _model(_said(_call(*call, "c1")), _said("done")), capabilities=[examples[which]]
    )

    response = await _route(server, "endpoint")(
        _factory().post("/agent/", data=_body("r1"), content_type="application/json")
    )
    events = _events(await _drain(response))

    assert len(examples) == 2
    assert events[-1]["type"] == "RUN_FINISHED"
    [result] = [e for e in events if e["type"] == "TOOL_CALL_RESULT" and e["toolCallId"] == "c1"]
    assert result.get("outcome") is None, result
