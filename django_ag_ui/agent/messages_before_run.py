from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from itertools import product
from typing import Any

from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.apply_json_patch import apply_json_patch
from django_ag_ui.agent.client_fold import ClientFold

# Events that begin a message at the end, and the field with its id; a result may land earlier.
_BEGINS = {
    "TEXT_MESSAGE_START": "messageId",
    "REASONING_MESSAGE_START": "messageId",
    "TOOL_CALL_START": "toolCallId",
}
_MAKES = {**_BEGINS, "TOOL_CALL_RESULT": "messageId"}


def messages_before_run(
    log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The first reading of ``stored`` a run ends in it from, for a log that kept no thread."""
    echoed = (log[0].event.get("input") or {}).get("messages") or []
    sent = {m.get("id"): m for m in echoed if m.get("role") != "activity"}
    before = [sent.get(m.get("id"), m) if m["role"] == "activity" else m for m in stored]
    asked = {m.get("id") for m in echoed if m.get("role") == "assistant"} | _drew(log, stored)
    starts = Counter(e.event["toolCallId"] for e in log if e.event.get("type") == "TOOL_CALL_START")
    again = {k for k, n in starts.items() if n > 1}
    readings = []
    roles = ("activity", "user", "assistant")
    guesses = product((_MAKES, _BEGINS), roles, (again, ()) if again else ((),))
    for makes, fell_back, unsure in guesses:
        own = _own(log, stored, echoed, makes)
        held = _undrawn(log, before, None if own else asked, fell_back, unsure)
        held = _unique([*held, *echoed])
        made = _folded(log, [m for m in held if m.get("id") not in own]).made
        prior = [m for m in held if m.get("id") not in made]
        end = _folded(log, prior).messages
        readings.append(prior)
        ids = {m.get("id") for m in stored}
        ended = [(m.get("id"), m["role"]) for m in end if m.get("id") in ids]
        if ended == [(m.get("id"), m["role"]) for m in stored]:
            return prior
    return readings[0]


def _folded(log: Sequence[RunLogEntry], messages: Sequence[dict[str, Any]]) -> ClientFold:
    fold = ClientFold(messages)
    for entry in log[1:]:
        fold.add(entry.event)
    return fold


def _drew(log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]]) -> set[Any]:
    """Ids of the stored drawings that hold what the run's own last left in them."""
    held = {m.get("id"): m.get("content") for m in stored if m["role"] == "activity"}
    left: dict[Any, Any] = {}
    for event in (e.event for e in log):
        with suppress(RecursionError, KeyError, TypeError, ValueError):
            if event["type"] == "ACTIVITY_SNAPSHOT":
                if event.get("replace") is not False or event["messageId"] not in left:
                    left[event["messageId"]] = event["content"]
            elif event["type"] == "ACTIVITY_DELTA":
                content = left[event["messageId"]] or {}
                left[event["messageId"]] = apply_json_patch(content, event.get("patch") or [])
    return {k for k, content in left.items() if k in held and held[k] == content}


def _own(
    log: Sequence[RunLogEntry],
    stored: Sequence[dict[str, Any]],
    echoed: Sequence[dict[str, Any]],
    makes: Mapping[str, str],
) -> set[Any]:
    """Stored ids after the run's new turn or from its first, less texts: the fold finds its own."""
    turn = {m.get("id") for m in echoed} - {None}
    made = {e.event.get(makes.get(str(e.event.get("type")), "")) for e in log} - {None}
    ids = [m.get("id") for m in stored]
    after_turn = max((i + 1 for i, k in enumerate(ids) if k in turn), default=len(ids))
    first_made = min((i for i, k in enumerate(ids) if k in made), default=len(ids))
    spoke = {m.get("id") for m in stored if m["role"] == "assistant" and m.get("content")}
    return {*ids[min(after_turn, first_made) :]} - spoke


def _undrawn(
    log: Sequence[RunLogEntry],
    stored: Sequence[dict[str, Any]],
    among: set[Any] | None,
    fell_back: str,
    unsure: Collection[Any],
) -> list[dict[str, Any]]:
    """``stored``, each drawing the run saved over a parent of its calls blank, in the role read."""
    ids = {m.get("id") for m in stored} - {*unsure}
    called: dict[str, dict[str, Any]] = {}
    drawn, over = set(), set()
    for event in (e.event for e in log):
        kind, parent = event.get("type"), str(event.get("parentMessageId"))
        if kind == "TOOL_CALL_START":
            held = {} if parent in drawn else called.setdefault(parent, {"role": fell_back})
            if event["toolCallId"] not in ids:
                held["role"] = "assistant"
            if event.get("subagentRunId") is not None and parent in called:
                called[parent].setdefault("subagentRunId", event["subagentRunId"])
        elif kind == "ACTIVITY_SNAPSHOT" and event.get("replace") is not False:
            drawn.add(str(event.get("messageId")))
            over |= {*called} & {str(event.get("messageId"))}
    blank = {k: {"content": "", **called[k]} for k in over if called[k]["role"] != "activity"}
    return [
        {"id": m["id"], **blank[str(m["id"])]}
        if m["role"] == "activity"
        and str(m.get("id")) in blank
        and (among is None or m["id"] in among)
        else m
        for m in stored
    ]


def _unique(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    first: dict[Any, dict[str, Any]] = {}
    for message in messages:
        first.setdefault(message.get("id"), message)
    return list(first.values())


__all__ = ["messages_before_run"]
