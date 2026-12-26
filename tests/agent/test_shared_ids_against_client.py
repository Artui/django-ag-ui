from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from django_ag_ui.agent.replay_head import replay_head
from tests.agent.test_a_replay_starts_where_the_run_did import through_the_view, wrong
from tests.agent.test_a_replay_where_agents_share_an_id import (
    ANSWERED_FIRST,
    HELD_TWICE,
    REACHED,
    SHARED_IN_THE_RUN,
    TAKEN_CALLS,
    beside_a_nameless_message,
)
from tests.agent.test_replay_against_client import (
    _sse,
    _verify,
    pytestmark,  # noqa: F401 - the same need for node and `npm ci`
)
from tests.agent.test_replay_head import log_of


@pytest.mark.parametrize("shape", TAKEN_CALLS)
@pytest.mark.django_db(transaction=True)
async def test_a_client_takes_a_call_whose_id_another_agent_used_before(
    shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run, shown = TAKEN_CALLS[shape]
    start = next(i for i, e in enumerate(run, 1) if e["type"] == "TOOL_CALL_START")

    found = await through_the_view({"run": run, "held": before}, tmp_path, monkeypatch)

    assert found["refused"] == {}
    empty = {k: v for k, v in found["held"].items() if "-empty-" in k}
    # Opened before the call began, a replay shows what the client that watched the run does.
    early = [k for k in empty if "-mid-" in k and int(k.rpartition("-")[2]) < start]
    assert len(early) == start - 1
    assert [k for k in early if empty.pop(k) != found["live"]] == []
    assert {tuple(m["id"] for m in messages) for messages in empty.values()} == {tuple(shown)}


@pytest.mark.django_db(transaction=True)
async def test_a_client_takes_the_replay_of_a_thread_holding_one_id_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run, _ = HELD_TWICE

    found = await through_the_view({"run": run, "held": before}, tmp_path, monkeypatch)

    assert found["refused"] == {}
    empty = {name: held for name, held in found["held"].items() if "-empty-" in name}
    assert [k for k, m in empty.items() if not {"a0", "r0"} <= {x["id"] for x in m}] == []


@pytest.mark.django_db(transaction=True)
async def test_a_client_takes_a_replay_of_a_thread_holding_a_message_without_an_id(
    tmp_path: Path,
) -> None:
    events = await beside_a_nameless_message()

    [result] = _verify({"it": {"streams": [_sse(events)]}}, tmp_path)["results"].values()

    assert result["ok"], result["error"]
    theirs = [m for m in result["messages"] if m.get("subagentRunId") == "subagent-call-1"]
    assert [m["role"] for m in theirs] == ["assistant", "tool"]


_AS_WATCHED = {**REACHED, "answered-first": ANSWERED_FIRST, "in-the-run": SHARED_IN_THE_RUN}


@pytest.mark.parametrize("shape", _AS_WATCHED)
@pytest.mark.django_db(transaction=True)
async def test_a_client_takes_an_event_for_an_earlier_message_of_another_agent(
    shape: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, run = _AS_WATCHED[shape]

    found = await through_the_view({"run": run, "held": before}, tmp_path, monkeypatch)

    assert found["refused"] == {}
    assert [name for name in wrong(found) if "-empty-" in name] == []


_EVERY = {**TAKEN_CALLS, **_AS_WATCHED, "held-twice": HELD_TWICE}


@pytest.mark.parametrize("shape", _EVERY)
def test_the_replay_knows_whose_messages_the_client_holds(shape: str, tmp_path: Path) -> None:
    def outline(messages: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
        return [
            (
                m["id"],
                m["role"],
                m.get("subagentRunId"),
                [c["id"] for c in m.get("toolCalls") or ()],
            )
            for m in messages
        ]

    before, run = _EVERY[shape][:2]
    for opened_at in range(1, len(run) + 1):
        head, fold = replay_head(log_of(run[:opened_at]), [], before)
        sent = [*head, *(fold.sent(event) for event in run[1:])]

        [result] = _verify({"it": {"streams": [_sse(sent)]}}, tmp_path)["results"].values()

        assert result["ok"], result["error"]
        assert outline(fold.messages) == outline(result["messages"])
        asked = {c["id"] for m in head[1]["messages"] for c in m.get("toolCalls") or ()}
        assert {m["toolCallId"] for m in head[1]["messages"] if m["role"] == "tool"} <= asked
