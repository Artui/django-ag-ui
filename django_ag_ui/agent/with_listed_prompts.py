from __future__ import annotations

from collections.abc import Collection, Sequence

from ag_ui.core import AssistantMessage, Message, ReasoningMessage, ToolMessage, UserMessage

from django_ag_ui.agent.types.thread_prompt import ThreadPrompt


def with_listed_prompts(
    messages: Sequence[Message],
    listed: Sequence[ThreadPrompt],
    copies: Sequence[Message],
    *,
    cut: Collection[str],
    whole: bool,
) -> list[Message]:
    """No reply stands between the prompts of one turn: that one answered an earlier copy."""
    chosen = _chosen(listed, [*messages, *copies])
    order = [prompt for prompt in listed if prompt.id in chosen]
    places = {prompt.id: at for at, prompt in enumerate(order)}
    stands = _stands(messages, order)
    out: list[Message] = []
    calls: set[str] = set()
    ends = _ends(order, stands)
    told, gone, asked = 0, False, -1
    for at, message in enumerate(messages):
        if not isinstance(message, UserMessage):
            replies = isinstance(message, AssistantMessage | ToolMessage | ReasoningMessage)
            gone = gone or (
                whole and isinstance(message, ToolMessage) and message.tool_call_id not in calls
            )
            if gone or (replies and at < asked):
                continue
            out.append(message)
            calls |= {call.id for call in getattr(message, "tool_calls", None) or []}
        elif message.id in cut:
            gone = True
        elif message.id not in places:
            gone = gone and whole
            out += [] if gone else [message]
        else:
            gone = whole and at < stands[message.id]
            if at == stands[message.id]:
                turn = order[places[message.id]].turn
                stop = max(n for n, one in enumerate(order) if one.turn == turn) + 1
                out += [chosen[one.id] for one in order[told:stop]]
                told = max(told, stop)
                asked = ends[turn]
    return [*out, *(chosen[one.id] for one in order[told:])]


def _chosen(listed: Sequence[ThreadPrompt], held: Sequence[Message]) -> dict[str, UserMessage]:
    """The copy of each prompt that is most like what the list says of it."""
    copies: dict[str, list[UserMessage]] = {}
    for message in held:
        if isinstance(message, UserMessage):
            copies.setdefault(message.id, []).append(message)
    return {one.id: max(copies[one.id], key=one.likeness) for one in listed if one.id in copies}


def _ends(order: Sequence[ThreadPrompt], stands: dict[str, int]) -> dict[int, int]:
    ends: dict[int, int] = {}
    for prompt in order:
        ends[prompt.turn] = max(ends.get(prompt.turn, -1), stands.get(prompt.id, -1))
    return ends


def _stands(messages: Sequence[Message], order: Sequence[ThreadPrompt]) -> dict[str, int]:
    """Where each prompt stands: at its first copy as listed, unless a later turn is ahead of it."""
    stands: dict[str, int] = {}
    for prompt in reversed(order):
        later = [stands[one.id] for one in order if one.turn > prompt.turn and one.id in stands]
        end = min(later, default=len(messages))
        held = [
            (at, all(prompt.likeness(message)))
            for at, message in enumerate(messages)
            if isinstance(message, UserMessage) and message.id == prompt.id
        ]
        if held := [copy for copy in held if copy[0] < end] or held:
            stands[prompt.id] = next((at for at, alike in held if alike), held[-1][0])
    return stands


__all__ = ["with_listed_prompts"]
