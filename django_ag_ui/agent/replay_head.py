from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from copy import deepcopy
from typing import Any

from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.client_fold import ClientFold
from django_ag_ui.agent.messages_before_run import messages_before_run

_TERMINAL = frozenset({"RUN_FINISHED", "RUN_ERROR"})
# The client keeps the copies it holds of a role a snapshot lacks, less activity types named here.
_GONE = "authoritativeActivityTypes"


def replay_head(
    log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]], *, after: int
) -> tuple[list[dict[str, Any]], int]:
    """A replay's opening events (no echoed prompt, which would go first), and their last seq."""
    if not log:
        return [], 0
    terminal = next((e.seq for e in log if e.event.get("type") in _TERMINAL), None)
    cut = after if terminal is None else min(after, terminal - 1)
    cut = max(min(cut, log[-1].seq), log[0].seq)
    prior, doubled, made = messages_before_run(log, stored)
    now = ClientFold(prior)
    for event in (e.event for e in log[1:] if e.seq <= cut):
        now.add(event)
    opening = now.unerased()
    roles = {m["role"] for m in opening}
    upto, order, stand = _stand_ins(log, cut, prior, roles)
    opening = _woven(opening, order, stand)
    opening, over = _accepted(opening, [e.event for e in log if e.seq > cut], now, doubled)
    opening = _landed(opening, [e.event for e in log if cut < e.seq <= upto], now, order)
    opening, calls = _unmoved(opening, over)
    opening, answers = _sent(opening, calls, prior, stored, made, log) if made else (opening, [])
    snapshot: dict[str, Any] = {"type": "MESSAGES_SNAPSHOT", "messages": opening}
    drawn = [m.get("activityType") for m in stored if m.get("role") == "activity"]
    if "activity" not in roles and (drawn or any(m["role"] == "activity" for m in opening)):
        snapshot["metadata"] = {"@ag-ui/client": {_GONE: drawn}}
    started = {k: v for k, v in log[0].event.items() if k != "input"}
    return [started, snapshot, *calls, *answers, *now.reopened()], cut


def _stand_ins(
    log: Sequence[RunLogEntry], cut: int, prior: Sequence[dict[str, Any]], roles: set[Any]
) -> tuple[int, list[Any], dict[Any, dict[str, Any]]]:
    """The seq the run's messages stand in to, the ids held there, and each stand-in, blank."""
    later = [(e.seq, e.event.get("type")) for e in log if e.seq > cut]
    thinks = [seq for seq, kind in later if kind == "REASONING_MESSAGE_START"]
    draws = [seq for seq, kind in later if kind == "ACTIVITY_SNAPSHOT"]
    thought = thinks[0] if thinks and "reasoning" not in roles else cut
    upto = max(thought, draws[-1] if draws and "activity" not in roles else cut)
    fold, made = ClientFold(prior, ids_only=True), {}
    for event in (e.event for e in log[1:] if e.seq <= upto):
        fold.add(event)
        for new in fold.made - {*made}:
            whole = upto > thought or event.get("replace") is False
            made[new] = (_blank(fold.held(new) or {}), whole)
    stand = {}
    for message_id, (first, whole) in made.items():
        last = fold.held(message_id) or {}
        if last["role"] != "activity":
            stand[message_id] = _blank(last)
        elif first["role"] != "activity" or whole:
            stand[message_id] = first
        else:
            stand[message_id] = {"id": message_id, "role": "assistant", "content": ""}
    return upto, [m.get("id") for m in fold.messages], stand


def _blank(message: dict[str, Any]) -> dict[str, Any]:
    """``message`` for its events to fill; a call under its own id stays, for want of a parent."""
    if "toolCalls" in message:
        calls = [c for c in message["toolCalls"] if c["id"] == message["id"]]
        return {**message, "toolCalls": deepcopy(calls)}
    return {**message}


def _woven(
    opening: Sequence[dict[str, Any]], order: Sequence[Any], stand: dict[Any, dict[str, Any]]
) -> list[dict[str, Any]]:
    """``opening``, one of each id, with each stand-in after the message before it in ``order``."""
    first: dict[Any, dict[str, Any]] = {}
    for message in opening:
        first.setdefault(message.get("id"), message)
    ids = [*first]
    place = len(ids)
    for message_id in order:
        if message_id in first:
            place = ids.index(message_id) + 1
        else:
            first[message_id] = stand[message_id]
            ids.insert(place, message_id)
            place += 1
    return [first[k] for k in ids]


def _accepted(
    opening: Sequence[dict[str, Any]],
    later: Sequence[dict[str, Any]],
    now: ClientFold,
    doubled: set[Any],
) -> tuple[list[dict[str, Any]], dict[Any, dict[str, Any]]]:
    """``opening`` less the owners a call to come is refused for, and drawings it may hold early."""
    owners = {m.get("id"): m.get("subagentRunId") for m in opening if m["role"] == "assistant"}
    calls = {c.get("id"): m.get("subagentRunId") for m in opening for c in m.get("toolCalls") or ()}
    drawn: dict[Any, dict[str, Any]] = {}
    refused = set()
    needed, unsent = now.needed(), {*doubled}
    for event in later:
        kind, parent = event.get("type"), event.get("parentMessageId")
        if kind == "ACTIVITY_SNAPSHOT" and event.get("replace") is not False:
            drawn.setdefault(str(event.get("messageId")), event)
        if kind != "TOOL_CALL_START":
            continue
        call, tag = event["toolCallId"], event.get("subagentRunId")
        needed |= {m.get("id") for m in opening if ClientFold.asks(m, call)} - {*drawn}
        if parent not in owners:
            continue
        if parent not in drawn:
            needed.add(parent)
        if (calls.get(call, owners[parent]) if tag is None else tag) == owners[parent]:
            continue
        if parent in needed:
            unsent.add(call if tag is None else parent)
        else:
            refused.add(parent)
    over = {k: _drawing(k, drawn[k]) for k in ({*drawn} & {*owners}) - needed}
    ids = [m.get("id") for m in now.messages]
    held = {*ids[:-1], *({*ids[-1:]} - (doubled & now.open_calls()))}
    late = next((i for i, m in enumerate(opening) if m.get("id") in unsent - held), len(opening))
    kept = [m for i, m in enumerate(opening) if i < late or m.get("id") in held]
    return [over[m["id"]] if m.get("id") in refused else m for m in kept], over


def _drawing(message_id: str, event: dict[str, Any]) -> dict[str, Any]:
    """The blank activity a client holds ``event`` from the start as."""
    blank = {"id": message_id, "role": "activity", "activityType": event["activityType"]}
    owner = {k: v for k, v in event.items() if k == "subagentRunId"}
    return {**blank, "content": {}, **owner}


def _landed(
    opening: list[dict[str, Any]],
    later: Sequence[dict[str, Any]],
    now: ClientFold,
    order: Sequence[Any],
) -> list[dict[str, Any]]:
    """``opening`` less each result still to come that its own event puts where the run did."""
    place = {k: i for i, k in reversed(list(enumerate(order)))}
    due = {m["id"] for m in opening if m["role"] == "tool"} - {m.get("id") for m in now.messages}
    events = [*now.reopened(), *later]
    alone = _alone(opening, events)
    while due:
        fold = ClientFold([m for m in opening if m.get("id") not in due], ids_only=True)
        for event in events:
            fold.add(event)
        ids = [m.get("id") for m in fold.messages]
        movable = alone if len(ids) == len({*ids}) else set()
        while wrong := _misplaced(ids, place) & due:
            due -= wrong
            if not wrong <= movable:
                break
            _put_back(ids, wrong, opening, due)
        else:
            break
    return [m for m in opening if m.get("id") not in due]


def _alone(opening: Sequence[dict[str, Any]], events: Sequence[dict[str, Any]]) -> set[Any]:
    """Ids of the answers whose call the run answers no other time."""
    answers = Counter(e.get("toolCallId") for e in events if e.get("type") == "TOOL_CALL_RESULT")
    return {m.get("id") for m in opening if answers[m.get("toolCallId")] == 1}


def _misplaced(ids: Sequence[Any], place: dict[Any, int]) -> set[Any]:
    """Ids that do not stand between their neighbours in the order the run had them."""
    at = [-1, *(place.get(k, len(place)) for k in ids), len(place) + 1]
    return {k for i, k in enumerate(ids) if not at[i] < at[i + 1] < at[i + 2]}


def _put_back(
    ids: list[Any], held: set[Any], opening: Sequence[dict[str, Any]], due: set[Any]
) -> None:
    """Move each of ``held`` in ``ids`` to where a fold that started out with it has it."""
    before: list[Any] = []
    for message in opening:
        message_id = message.get("id")
        if message_id in held:
            ids.remove(message_id)
            ids.insert(ids.index(before[-1]) + 1 if before else 0, message_id)
        if message_id not in due:
            before = [message_id]


def _sent(
    opening: list[dict[str, Any]],
    calls: Sequence[dict[str, Any]],
    prior: Sequence[dict[str, Any]],
    stored: Sequence[dict[str, Any]],
    made: set[Any],
    log: Sequence[RunLogEntry],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``opening`` less each answer a client holding ``prior`` appends too low, and its events."""
    row = {m.get("id") for m in stored}
    held = {m.get("id") for m in prior} & row
    order = [m.get("id") for m in opening]
    last = max((i for i, k in enumerate(order) if k in held), default=0)
    late = [m for m in opening[:last] if m["role"] == "tool" and m.get("id") not in held]
    ids = {m["id"] for m in late}
    drawings = [e.event for e in log if e.event.get("type") == "ACTIVITY_SNAPSHOT"]
    drawn = {str(e.get("messageId")) for e in drawings}
    saved = any(m.get("id") in made and m["role"] != "tool" for m in stored)
    kept = [m for m in opening if m.get("id") not in ids]
    if ids & drawn or any((k in row) != saved for k in ids) or _moved(kept) is not None:
        return opening, []
    events = [event for m in late for event in ClientFold.result_events(m)]
    fold = ClientFold(kept, ids_only=True)
    for event in (*calls, *events):
        fold.add(event)
    if [m.get("id") for m in fold.messages] != order:
        return opening, []
    return kept, events


def _unmoved(
    messages: list[dict[str, Any]], over: dict[Any, dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``messages`` less each call the client would move an answer to, and the events adding it."""
    kept = list(messages)
    while (moved := _moved(kept)) is not None:
        at, call_id = moved
        holders = [i for i, m in enumerate(kept) if ClientFold.asks(m, call_id)]
        early = next((i for i in holders if kept[i].get("id") in over), None)
        if early is not None and len(holders) > 1:
            kept[early] = over[kept[early]["id"]]
            continue
        ids = [c.get("id") for c in kept[at]["toolCalls"]]
        kept[at] = {**kept[at], "toolCalls": kept[at]["toolCalls"][: ids.index(call_id)]}
    events = []
    for message, sent in zip(messages, kept, strict=True):
        if sent["role"] != message["role"]:
            continue
        for call in (message.get("toolCalls") or ())[len(sent.get("toolCalls") or ()) :]:
            events += ClientFold.call_events(message, call)
    return kept, events


def _moved(messages: Sequence[dict[str, Any]]) -> tuple[int, Any] | None:
    """A message and its call that the client's repair of a snapshot would move an answer to."""
    waiting: dict[Any, list[int]] = {}
    issued: Counter[Any] = Counter()
    early: dict[Any, None] = {}
    spoke = -1
    for at, message in enumerate(messages):
        call = message.get("toolCallId")
        if message["role"] == "tool" and call not in waiting:
            early[call] = None
        elif message["role"] == "tool" and spoke in waiting[call]:
            waiting[call].remove(spoke)
        elif message["role"] == "tool" and waiting[call]:
            return waiting[call][-1], call
        elif message["role"] not in ("tool", "activity", "reasoning"):
            spoke = at
            for k in (c.get("id") for c in message.get("toolCalls") or ()):
                waiting.setdefault(k, []).append(at)
                issued[k] += 1
    return next(((waiting[k][0], k) for k in early if issued[k] == 1 and waiting[k]), None)


__all__ = ["replay_head"]
