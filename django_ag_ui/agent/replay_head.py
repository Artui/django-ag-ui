from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping, Sequence
from contextlib import suppress
from copy import deepcopy
from itertools import product
from typing import Any

from django_spec_agents.persistence.types.run_log_entry import RunLogEntry

from django_ag_ui.agent.apply_json_patch import apply_json_patch

_NAMES = frozenset(
    {"TEXT_MESSAGE_START", "REASONING_MESSAGE_START", "TOOL_CALL_START", "TOOL_CALL_RESULT"}
)
_TERMINAL = frozenset({"RUN_FINISHED", "RUN_ERROR"})
# Events that begin a message at the end, and the field with its id; a result may land earlier.
_BEGINS = {
    "TEXT_MESSAGE_START": "messageId",
    "REASONING_MESSAGE_START": "messageId",
    "TOOL_CALL_START": "toolCallId",
}
_MAKES = {**_BEGINS, "TOOL_CALL_RESULT": "messageId"}
# Events that change what a message holds, never an id or a role.
_ID_FREE = frozenset(
    {
        "TEXT_MESSAGE_CONTENT",
        "REASONING_MESSAGE_CONTENT",
        "TOOL_CALL_ARGS",
        "TEXT_MESSAGE_END",
        "REASONING_MESSAGE_END",
        "ACTIVITY_DELTA",
        "REASONING_ENCRYPTED_VALUE",
    }
)
# The client keeps the copies it holds of a role a snapshot lacks, less activity types named here.
_GONE = "authoritativeActivityTypes"
# What an activity event may raise on input the client would shrug off.
_REFUSED = (RecursionError, KeyError, TypeError, ValueError)

# Each opener the verifier tracks, the field naming its entity, and what closes it.
_OPENERS = {
    "TEXT_MESSAGE_START": ("messageId", ("TEXT_MESSAGE_END",)),
    "TOOL_CALL_START": ("toolCallId", ("TOOL_CALL_END",)),
    "REASONING_START": ("messageId", ("REASONING_END",)),
    "REASONING_MESSAGE_START": ("messageId", ("REASONING_MESSAGE_END",)),
    "SUBAGENT_STARTED": ("subagentRunId", ("SUBAGENT_FINISHED", "SUBAGENT_ERROR")),
    "STEP_STARTED": ("stepName", ("STEP_FINISHED",)),
}
_CLOSERS = {closer: opener for opener, (_, closers) in _OPENERS.items() for closer in closers}


def replay_head(
    log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]], *, after: int
) -> tuple[list[dict[str, Any]], int]:
    """A replay's opening events (no echoed prompt, which would go first), and their last seq."""
    if not log:
        return [], 0
    terminal = next((e.seq for e in log if e.event.get("type") in _TERMINAL), None)
    cut = after if terminal is None else min(after, terminal - 1)
    cut = max(min(cut, log[-1].seq), log[0].seq)
    first = log[0].event
    echoed = (first.get("input") or {}).get("messages") or []
    prior, ends = _prior(log, stored, echoed)
    prefix = _Fold(prior)
    for entry in log[1:]:
        if entry.seq <= cut:
            prefix.add(entry.event)
    redrawn = prefix.redrawn()
    erased = prefix.erased
    opening = [m if m.get("id") not in redrawn else _erased(m, erased) for m in prefix.messages]
    opening = _unique(opening)
    roles = {m.get("role") for m in opening}
    doubled = {k for k, n in Counter(ends).items() if n > 1}
    begun, early = opening, set()
    for _ in range(2):
        opening = begun
        if "reasoning" not in roles or "activity" not in roles:
            opening = _placeholders(log, cut, begun, roles, prior, prefix.open_calls(), early)
        opening, early = _disowned(log, cut, opening, prefix, doubled)
        if not early:
            break
    opening, calls = _unanswered(opening)
    snapshot: dict[str, Any] = {"type": "MESSAGES_SNAPSHOT", "messages": opening}
    drawn = [m.get("activityType") for m in stored if m.get("role") == "activity"]
    if "activity" not in roles and (drawn or any(m["role"] == "activity" for m in opening)):
        snapshot["metadata"] = {"@ag-ui/client": {_GONE: drawn}}
    started = {k: v for k, v in first.items() if k != "input"}
    return [started, snapshot, *calls, *prefix.reopen()], cut


def _prior(
    log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]], echoed: Sequence[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[Any]]:
    """The messages before the run, the first reading the run would end in, and the ids it does."""
    sent = {m.get("id"): m for m in echoed if m.get("role") != "activity"}
    before = [sent.get(m.get("id"), m) if m["role"] == "activity" else m for m in stored]
    asked = {m.get("id") for m in echoed if m.get("role") == "assistant"} | _left(log, stored)
    starts = Counter(e.event["toolCallId"] for e in log if e.event.get("type") == "TOOL_CALL_START")
    again = {k for k, n in starts.items() if n > 1}
    readings = []
    for own in (_own(log, stored, echoed, _MAKES), _own(log, stored, echoed, _BEGINS)):
        for role, unsure in product(("activity", "user", "assistant"), (again, set())):
            if unsure is not again and not again:
                continue
            held = [*_undrawn(log, before, None if own else asked, role, unsure), *echoed]
            whole = _folded(log, _unique([m for m in held if m.get("id") not in own]))
            prior = _unique([m for m in held if m.get("id") not in whole.made])
            end = _folded(log, prior).messages
            readings.append((prior, [m.get("id") for m in end]))
            if _shapes(stored) == _shapes(end, stored):
                return readings[-1]
    return readings[0]


def _folded(log: Sequence[RunLogEntry], messages: Sequence[dict[str, Any]]) -> _Fold:
    fold = _Fold(messages, ids_only=True)
    for entry in log[1:]:
        fold.add(entry.event)
    return fold


def _shapes(
    messages: Sequence[dict[str, Any]], among: Sequence[dict[str, Any]] | None = None
) -> list[tuple[Any, Any, set[Any]]]:
    """What tells apart two ends of a run: each message's id, role and calls, in order."""
    ids = {m.get("id") for m in (messages if among is None else among)}
    return [
        (m.get("id"), m["role"], {c.get("id") for c in m.get("toolCalls") or ()})
        for m in messages
        if m.get("id") in ids
    ]


def _left(log: Sequence[RunLogEntry], stored: Sequence[dict[str, Any]]) -> set[Any]:
    """Ids of the stored drawings that hold what the run's own last left in them."""
    held = {m.get("id"): m.get("content") for m in stored if m["role"] == "activity"}
    fold = _Fold([])
    for event in (e.event for e in log if str(e.event.get("type")).startswith("ACTIVITY")):
        fold.add(event)
    return {m["id"] for m in fold.messages if m["id"] in held and held[m["id"]] == m["content"]}


def _placeholders(
    log: Sequence[RunLogEntry],
    cut: int,
    opening: Sequence[dict[str, Any]],
    roles: set[Any],
    prior: Sequence[dict[str, Any]],
    reopened: set[Any],
    early: set[Any],
) -> list[dict[str, Any]]:
    """The run's messages, blank, to its first thought or last drawing past ``cut``, if missing."""
    later = [e for e in log if e.seq > cut]
    thinks = [e.seq for e in later if e.event.get("type") == "REASONING_MESSAGE_START"]
    draws = [e.seq for e in later if e.event.get("type") == "ACTIVITY_SNAPSHOT"]
    thought = thinks[0] if thinks and "reasoning" not in roles else cut
    upto = max(thought, draws[-1] if draws and "activity" not in roles else cut)
    fold, first = _Fold(prior, ids_only=True), {}
    before_ids = {m.get("id") for m in prior}
    for entry in log[1:]:
        if entry.seq <= upto:
            fold.add(entry.event)
        if entry.seq <= thought or entry.seq > upto:
            continue
        for message in fold.messages:
            first.setdefault(message.get("id"), deepcopy(message))
    merged = _merged(log)
    msgs = fold.messages
    stand = {
        m["id"]: _stand_in(m, first.get(m["id"]), str(m["id"]) in merged, fold.erased)
        for m in msgs
        if m.get("id") not in before_ids
    }
    keeps = {m.get("id"): {c.get("id") for c in m.get("toolCalls") or ()} for m in msgs}
    for m in msgs:
        if fold.askers.get(m.get("id")) is not None:
            keeps[fold.askers[m["id"]]].add(m["toolCallId"])
    asked = [
        {**m, "role": "assistant", "toolCalls": [{"id": k} for k in keeps[m.get("id")]]}
        if keeps[m.get("id")]
        else m
        for m in msgs
    ]
    later_on: list[dict[str, Any]] = []
    sent = {**stand, **{m.get("id"): m for m in opening}}
    for i in range(len(msgs) - 1, -1, -1):
        m = msgs[i]
        if m.get("id") in fold.askers and m.get("id") in stand:
            lands = _landing([*asked[:i], *later_on], m["toolCallId"])
            if lands == (i, fold.askers[m["id"]]) and lands[1] not in early:
                stand.pop(m["id"])
                continue
        later_on.insert(0, sent.get(m.get("id"), m))
    needed = {e.event["toolCallId"] for e in later if e.event.get("type") == "TOOL_CALL_START"}
    kept = [_without(m, keeps.get(m.get("id"), set()) | needed | reopened) for m in opening]
    return _woven(kept, fold.messages, stand)


def _disowned(
    log: Sequence[RunLogEntry],
    cut: int,
    opening: Sequence[dict[str, Any]],
    prefix: _Fold,
    doubled: set[Any],
) -> tuple[list[dict[str, Any]], set[Any]]:
    """``opening`` less the owners a later call would be refused for: drawn already, or left out."""
    owners = {m.get("id"): m.get("subagentRunId") for m in opening if m["role"] == "assistant"}
    calls = {c.get("id"): m.get("subagentRunId") for m in opening for c in m.get("toolCalls") or ()}
    drawn: dict[Any, dict[str, Any]] = {}
    held, unsent = {m.get("id") for m in prefix.messages}, {*doubled}
    reopened = prefix.open_calls()
    last = {m.get("id") for m in prefix.messages[-1:]} - {m.get("id") for m in prefix.messages[:-1]}
    held -= last & doubled & reopened
    called = {m.get("id") for m in prefix.messages if any(_asks(m, k) for k in reopened)}
    called |= set(prefix.redrawn())
    drawings: dict[Any, dict[str, Any]] = {}
    for event in (e.event for e in log if e.seq > cut):
        kind, parent = event.get("type"), event.get("parentMessageId")
        if kind == "ACTIVITY_SNAPSHOT" and event.get("replace") is not False:
            drawn.setdefault(str(event.get("messageId")), event)
        if kind != "TOOL_CALL_START" or parent not in owners:
            continue
        call, tag = event["toolCallId"], event.get("subagentRunId")
        if parent not in drawn:
            called.add(parent)
        if (calls.get(call, owners[parent]) if tag is None else tag) == owners[parent]:
            continue
        if parent in called:
            unsent.add(call if tag is None else parent)
        else:
            blank = {"id": parent, "role": "activity", "content": {}}
            blank["activityType"] = drawn[parent]["activityType"]
            drawings[parent] = _tag(blank, drawn[parent])
    late = [i for i, m in enumerate(opening) if m.get("id") in unsent - held]
    sent = [
        drawings.get(m.get("id"), m)
        for i, m in enumerate(opening)
        if not late or i < late[0] or m.get("id") in held
    ]
    return sent, {*drawings}


def _unanswered(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """``messages`` less each call the client would move an answer to, and the events adding it."""
    kept, pulled = list(messages), _pulled(messages)
    while pulled:
        at, call_id = pulled.pop()
        calls = kept[at]["toolCalls"]
        first = next(i for i, c in enumerate(calls) if c.get("id") == call_id)
        kept[at] = {**kept[at], "toolCalls": calls[:first]}
        pulled = _pulled(kept)
    events = []
    for message, sent in zip(messages, kept, strict=True):
        for call in (message.get("toolCalls") or ())[len(sent.get("toolCalls") or ()) :]:
            events += _call_events(message, call)
    return kept, events


def _pulled(messages: Sequence[dict[str, Any]]) -> list[tuple[int, Any]]:
    """The calls, by message, that the client's repair would move a drifted answer to."""
    issued: dict[Any, list[int]] = {}
    unanswered: dict[Any, list[int]] = {}
    drifted, first = {}, set()
    anchor = -1
    for at, message in enumerate(messages):
        call = message.get("toolCallId")
        if message["role"] == "tool" and call not in issued:
            first.add(call)
        elif message["role"] == "tool" and anchor in unanswered[call]:
            unanswered[call].remove(anchor)
        elif message["role"] == "tool":
            drifted.setdefault(call, set()).update(unanswered[call])
        elif message["role"] not in ("activity", "reasoning"):
            anchor = at
            for k in (c.get("id") for c in message.get("toolCalls") or ()):
                issued.setdefault(k, []).append(at)
                unanswered.setdefault(k, []).append(at)
    late = [(slots[0], k) for k, slots in issued.items() if k in first and len(slots) == 1]
    late = [(at, k) for at, k in late if at in unanswered[k]]
    return late + [(at, k) for k, slots in drifted.items() for at in slots if at in unanswered[k]]


def _call_events(message: dict[str, Any], call: dict[str, Any]) -> list[dict[str, Any]]:
    """The events that add ``call`` to the ``message`` the client holds."""
    named = {"toolCallId": call["id"]}
    start = _carry(
        _tag(
            {
                "type": "TOOL_CALL_START",
                **named,
                "toolCallName": call["function"]["name"],
                "parentMessageId": message["id"],
            },
            message,
        ),
        call,
    )
    args = call["function"]["arguments"]
    sealed = {"type": "REASONING_ENCRYPTED_VALUE", "subtype": "tool-call", "entityId": call["id"]}
    return [
        start,
        *([_args(start, args)] if args else ()),
        {"type": "TOOL_CALL_END", **named},
        *(
            [{**sealed, "encryptedValue": call["encryptedValue"]}]
            if "encryptedValue" in call
            else ()
        ),
    ]


def _merged(log: Sequence[RunLogEntry]) -> set[str]:
    """Ids a merging drawing names first, which the client draws only where nothing else stands."""
    first: dict[str, dict[str, Any]] = {}
    for event in (e.event for e in log):
        kind = event.get("type")
        if kind in _NAMES or kind == "ACTIVITY_SNAPSHOT":
            named = event.get("messageId") if kind != "TOOL_CALL_START" else None
            first.setdefault(
                str(named or event.get("parentMessageId") or event.get("toolCallId")), event
            )
    return {
        k
        for k, e in first.items()
        if e["type"] == "ACTIVITY_SNAPSHOT" and e.get("replace") is False
    }


def _without(message: dict[str, Any], called: set[Any]) -> dict[str, Any]:
    """``message`` less the calls a later drawing over it erases, which the client regroups by."""
    calls = message.get("toolCalls")
    if not calls or all(c.get("id") in called for c in calls):
        return message
    return {**message, "toolCalls": [c for c in calls if c.get("id") in called]}


def _stand_in(
    message: dict[str, Any], first: dict[str, Any] | None, merged: bool, erased: Mapping[Any, Any]
) -> dict[str, Any]:
    """``message`` blank (a drawing as the calls it erased); a merged drawing kept whole."""
    if first is not None and not (first["role"] == "activity" and message["id"] in erased):
        return first if first["role"] == "activity" else _blank(first)
    if merged:
        return message
    under = erased.get(message["id"]) or {}
    return _blank(under) if "toolCalls" in under else _tag({**_blank(message)}, under)


def _blank(message: dict[str, Any]) -> dict[str, Any]:
    """``message`` for its events to fill; a call under its own id stays, for want of a parent."""
    if message["role"] == "activity":
        return {"id": message["id"], "role": "assistant", "content": ""}
    if "toolCalls" in message:
        calls = [c for c in message["toolCalls"] if c["id"] == message["id"]]
        return {**message, "toolCalls": calls}
    return message


class _Fold:
    """The client reducer's view of a run's events over the messages held before it."""

    def __init__(self, prior: Sequence[dict[str, Any]], *, ids_only: bool = False) -> None:
        self._ids_only = ids_only
        self.messages: list[dict[str, Any]] = list(prior)
        self.made: set[Any] = set()
        self._open: dict[tuple[Any, Any], tuple[int, dict[str, Any]]] = {}
        self._seen = 0
        self._holders: dict[Any, Any] = {}
        self._restarted: set[Any] = set()
        self._erased_at: dict[Any, int] = {}
        self.erased: dict[Any, dict[str, Any]] = {}
        self.askers: dict[Any, Any] = {}

    def add(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        self._seen += 1
        if kind in _OPENERS:
            self._open[(kind, _key(kind, event))] = (self._seen, event)
        elif kind in _CLOSERS:
            opener = _CLOSERS[kind]
            self._open.pop((opener, _key(opener, event)), None)
        self._reduce(kind, event)

    def open_calls(self) -> set[Any]:
        return {e["toolCallId"] for _, e in self._open.values() if e["type"] == "TOOL_CALL_START"}

    def redrawn(self) -> dict[Any, int]:
        """Each message a drawing erased while a call in it was open, with when it was drawn."""
        out = {}
        for seen, event in self._open.values():
            holder = self._holders.get(event.get("toolCallId"))
            if event["type"] == "TOOL_CALL_START" and self._erased_at.get(holder, 0) > seen:
                out[holder] = self._erased_at[holder]
        return out

    def reopen(self) -> list[dict[str, Any]]:
        """Each open entity's opener in log order, a call's with its arguments, erasures redrawn."""
        out: list[dict[str, Any]] = []
        redraws = [(seen, {"type": "", "messageId": m}) for m, seen in self.redrawn().items()]
        for _, event in sorted([*self._open.values(), *redraws], key=lambda opened: opened[0]):
            if not event["type"]:
                out.append(_redraw(self._held(event["messageId"]) or {}))
                continue
            out.append(event)
            if event["type"] == "TOOL_CALL_START":
                args = self._call(event["toolCallId"])["function"]["arguments"]
                if args and event["toolCallId"] not in self._restarted:
                    out.append(_args(event, args))
        return out

    def _reduce(self, kind: Any, event: dict[str, Any]) -> None:
        if self._ids_only and kind in _ID_FREE:
            return
        if kind == "TEXT_MESSAGE_START":
            self._message(event["messageId"], event.get("role") or "assistant", event)
        elif kind == "TEXT_MESSAGE_CONTENT" or kind == "REASONING_MESSAGE_CONTENT":
            self._by_id(event["messageId"])["content"] += event["delta"]
        elif kind == "REASONING_MESSAGE_START":
            self._message(event["messageId"], "reasoning", event)
        elif kind == "TOOL_CALL_START":
            self._start_call(event)
        elif kind == "TOOL_CALL_ARGS":
            call = self._call(event["toolCallId"])["function"]
            if event["toolCallId"] in self._restarted:
                self._restarted.remove(event["toolCallId"])
                call["arguments"] = ""
            call["arguments"] += event["delta"]
        elif kind == "TEXT_MESSAGE_END" or kind == "REASONING_MESSAGE_END":
            _carry(self._by_id(event["messageId"]), event)
        elif kind == "TOOL_CALL_RESULT":
            self._result(event)
        elif kind == "REASONING_ENCRYPTED_VALUE":
            self._encrypted(event)
        elif kind == "ACTIVITY_SNAPSHOT":
            with suppress(*_REFUSED):
                self._snapshot(event)
        elif kind == "ACTIVITY_DELTA":
            with suppress(*_REFUSED):
                self._delta(event)

    def _message(self, message_id: str, role: str, event: dict[str, Any]) -> None:
        named = {} if event.get("name") is None else {"name": event["name"]}
        message = _tag({"id": message_id, "role": role, "content": "", **named}, event)
        self._append(_carry(message, event))

    def _append(self, message: dict[str, Any]) -> None:
        self.made.add(message["id"])
        self.messages.append(message)

    def _start_call(self, event: dict[str, Any]) -> None:
        call_id, parent_id = event["toolCallId"], event.get("parentMessageId")
        at = self._holder(call_id)
        if at is not None:
            self._restarted.add(call_id)
            self._holders[call_id] = self.messages[at].get("id")
            call = _carry(self._call(call_id), event)
            call["function"]["name"] = event["toolCallName"]
            return
        at = None if parent_id is None else self._at(parent_id)
        if at is None or self.messages[at]["role"] != "assistant":
            fallback = call_id if at is not None or parent_id is None else parent_id
            self._append(_tag({"id": fallback, "role": "assistant", "toolCalls": []}, event))
            at = len(self.messages) - 1
        parent = self._editable(at)
        self._holders[call_id] = parent["id"]
        call = {"id": call_id, "type": "function"}
        call["function"] = {"name": event["toolCallName"], "arguments": ""}
        parent["toolCalls"] = [*(parent.get("toolCalls") or ()), _carry(call, event)]

    def _result(self, event: dict[str, Any]) -> None:
        message = {
            "id": event["messageId"],
            "toolCallId": event["toolCallId"],
            "role": event.get("role") or "tool",
            "content": event["content"],
        }
        self.made.add(message["id"])
        at, self.askers[message["id"]] = _landing(self.messages, event["toolCallId"])
        self.messages.insert(at, _carry(_tag(message, event), event))

    def _encrypted(self, event: dict[str, Any]) -> None:
        """Keep an opaque value on the call or message it names, as the client's reducer does."""
        entity_id = event["entityId"]
        if event["subtype"] == "tool-call":
            self._call(entity_id)["encryptedValue"] = event["encryptedValue"]
            return
        at = self._at(entity_id)
        if at is not None and self.messages[at]["role"] != "activity":
            self._editable(at)["encryptedValue"] = event["encryptedValue"]

    def _held(self, message_id: str) -> dict[str, Any] | None:
        at = self._at(message_id)
        return None if at is None else self.messages[at]

    def _at(self, message_id: str) -> int | None:
        return next((i for i, m in enumerate(self.messages) if m.get("id") == message_id), None)

    def _put(self, message: dict[str, Any]) -> None:
        """Keep ``message`` where its id sits, else last, if encodable."""
        json.dumps({"messages": [message]})
        at = self._at(message["id"])
        if at is not None:
            self.messages[at] = message
        else:
            self._append(message)

    def _snapshot(self, event: dict[str, Any]) -> None:
        held = self._held(event["messageId"])
        replace = event.get("replace") is not False
        existing = held if held is not None and held.get("role") == "activity" else None
        if existing is not None and not replace:
            message = {**existing}
        elif held is None or replace:
            kept = {} if existing is None else existing
            base = {k: v for k, v in kept.items() if k != "subagentRunId"}
            new = {
                "id": event["messageId"],
                "role": "activity",
                "activityType": event["activityType"],
            }
            message = _tag({**base, **new, "content": event["content"]}, event)
        else:
            return
        if held is not None and existing is None:
            self._erased_at.setdefault(event["messageId"], self._seen)
            self.erased.setdefault(event["messageId"], held)
        self._put(_carry(message, event))

    def _delta(self, event: dict[str, Any]) -> None:
        held = self._held(event["messageId"])
        if held is None or held.get("role") != "activity":
            return
        message = _carry({**held}, event)
        content = {} if held.get("content") is None else held["content"]
        patch = [] if event.get("patch") is None else event["patch"]
        with suppress(*_REFUSED):
            patched, activity_type = apply_json_patch(content, patch), event["activityType"]
            message["content"], message["activityType"] = patched, activity_type
        self._put(message)

    def _by_id(self, message_id: str) -> dict[str, Any]:
        """The message text goes to: a throwaway for an activity, whose text the client ignores."""
        message = next(m for m in self.messages if m.get("id") == message_id)
        return {"content": ""} if message["role"] == "activity" else message

    def _call(self, call_id: str) -> dict[str, Any]:
        """The call arguments go to: a throwaway once an activity has replaced its message."""
        at = self._holder(call_id)
        if at is None:
            return {"function": {"arguments": ""}}
        return next(c for c in self._editable(at)["toolCalls"] if c.get("id") == call_id)

    def _holder(self, call_id: str) -> int | None:
        return next((i for i, m in enumerate(self.messages) if _asks(m, call_id)), None)

    def _editable(self, at: int) -> dict[str, Any]:
        """The message at ``at``, copied first when it is a stored one."""
        message = self.messages[at]
        if message.get("id") not in self.made:
            message = self.messages[at] = deepcopy(message)
        return message


def _landing(messages: Sequence[dict[str, Any]], call_id: str) -> tuple[int, Any]:
    """Where the client puts a result, past its call and any results, and who asked that call."""
    asker, latest, answered = None, None, False
    for at in range(len(messages) - 1, -1, -1):
        message = messages[at]
        if message["role"] == "tool" and message.get("toolCallId") == call_id:
            answered = True
        elif message["role"] == "assistant" and _asks(message, call_id):
            latest = at if latest is None else latest
            if not answered:
                asker = at
                break
            answered = False
    asker = latest if asker is None else asker
    if asker is None:
        return len(messages), None
    at = asker + 1
    while at < len(messages) and messages[at]["role"] in ("tool", "activity"):
        at += 1
    return at, messages[asker].get("id")


def _erased(message: dict[str, Any], erased: Mapping[Any, Any]) -> dict[str, Any]:
    """A drawing as the message it erased, owner kept and own calls blank, for reopened calls."""
    under = erased.get(message["id"]) or {}
    calls = under.get("toolCalls") or ()
    own = [
        {**c, "function": {**c["function"], "arguments": ""}}
        for c in calls
        if c["id"] == message["id"]
    ]
    blank = _tag({"id": message["id"], "role": "assistant", "content": ""}, under)
    return {**blank, "toolCalls": own} if own else blank


def _redraw(message: dict[str, Any]) -> dict[str, Any]:
    """The event that draws ``message`` again, whole, over what the client holds under its id."""
    keys = ("messageId", "activityType", "content", "metadata", "subagentRunId")
    values = (message.get("id"), message.get("activityType"), message.get("content"))
    values += (message.get("metadata"), message.get("subagentRunId"))
    event = {k: v for k, v in zip(keys, values, strict=True) if v is not None}
    return {"type": "ACTIVITY_SNAPSHOT", **event}


def _asks(message: dict[str, Any], call_id: str) -> bool:
    return any(c.get("id") == call_id for c in message.get("toolCalls") or ())


def _key(opener: str, event: dict[str, Any]) -> Any:
    """What the verifier keys an entity by; a step is per owner, so its owner joins the name."""
    name = event[_OPENERS[opener][0]]
    return (event.get("subagentRunId"), name) if opener == "STEP_STARTED" else name


def _args(start: dict[str, Any], args: str) -> dict[str, Any]:
    return _tag({"type": "TOOL_CALL_ARGS", "toolCallId": start["toolCallId"], "delta": args}, start)


def _tag(target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """``target`` carrying ``event``'s subagent, as the client's reducer attributes it."""
    if event.get("subagentRunId") is not None:
        target["subagentRunId"] = event["subagentRunId"]
    return target


def _carry(target: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    """``target`` with ``event``'s metadata merged in key by key, as the client's reducer does."""
    if event.get("metadata") is not None:
        target["metadata"] = {**(target.get("metadata") or {}), **event["metadata"]}
    return target


def _own(
    log: Sequence[RunLogEntry],
    stored: Sequence[dict[str, Any]],
    echoed: Sequence[dict[str, Any]],
    makes: Mapping[str, str],
) -> set[Any]:
    """Ids of the stored messages this run wrote: those after its new turn or from its first."""
    turn = {m.get("id") for m in echoed} - {None}
    made = {e.event.get(makes.get(str(e.event.get("type")), "")) for e in log} - {None}
    after_turn = max(
        (i + 1 for i, m in enumerate(stored) if m.get("id") in turn), default=len(stored)
    )
    first_made = min((i for i, m in enumerate(stored) if m.get("id") in made), default=len(stored))
    return {m.get("id") for m in stored[min(after_turn, first_made) :]}


def _undrawn(
    log: Sequence[RunLogEntry],
    stored: Sequence[dict[str, Any]],
    among: set[Any] | None,
    fell_back: str,
    unsure: set[Any],
) -> list[dict[str, Any]]:
    """``stored`` with each drawing the run saved over a parent of its calls blank, as called."""
    ids = {m.get("id") for m in stored} - unsure
    called: dict[str, dict[str, Any]] = {}
    drawn, over = set(), set()
    for event in (e.event for e in log):
        kind, parent = event.get("type"), str(event.get("parentMessageId"))
        if kind == "TOOL_CALL_START" and parent not in drawn:
            held = _tag(called.setdefault(parent, {"role": fell_back}), event)
            if event["toolCallId"] not in ids:
                held["role"] = "assistant"
        elif kind == "ACTIVITY_SNAPSHOT" and event.get("replace") is not False:
            drawn.add(str(event.get("messageId")))
            over |= {*called} & {str(event.get("messageId"))}
    return [
        {"id": m["id"], "content": "", **called[str(m["id"])]}
        if m["role"] == "activity"
        and str(m.get("id")) in over
        and called[str(m["id"])]["role"] != "activity"
        and (among is None or m["id"] in among)
        else m
        for m in stored
    ]


def _woven(
    opening: Sequence[dict[str, Any]], order: list[dict[str, Any]], stand: dict[Any, dict[str, Any]]
) -> list[dict[str, Any]]:
    """``opening`` with each stand-in placed after the message before it in ``order``."""
    woven = list(opening)
    place = len(woven)
    for message in order:
        ids = [m.get("id") for m in woven]
        if message.get("id") in ids:
            place = ids.index(message.get("id")) + 1
        elif message.get("id") in stand:
            woven.insert(place, stand[message.get("id")])
            place += 1
    return woven


def _unique(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    first: dict[Any, dict[str, Any]] = {}
    for message in messages:
        first.setdefault(message.get("id"), message)
    return list(first.values())


__all__ = ["replay_head"]
