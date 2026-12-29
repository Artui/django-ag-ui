from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from typing import Any

Outcomes = list[dict[str, Any]]


def _pieces(message: dict[str, Any]) -> Iterator[str]:
    """What the message holds, by a name that no version of the package decides."""
    role, content = message["role"], message.get("content")
    if role == "user":
        prompt = str((message.get("metadata") or {}).get("m") or message.get("id") or content)
        yield f"prompt {prompt}"
        text = [{"type": "text", "text": content}]
        parts: list[Any] = content if isinstance(content, list) else text
        for part in parts:
            if part["type"] != "text":
                yield " ".join([part["type"], *_told(part), "of", prompt])
            elif part["text"] != prompt:
                yield f"text {part['text']!r} of {prompt}"
    elif role == "tool":
        yield f"result {message['toolCallId']}"
    else:
        yield from (f"call {call['id']}" for call in message.get("toolCalls") or ())
        if content:
            yield f"{role} {content}"


def _told(part: dict[str, Any]) -> list[str]:
    """Which file it is, so that another one in its place is seen."""
    return [part["source"]["value"]] if "source" in part else []


def _held(outcome: dict[str, Any]) -> Counter[str]:
    return Counter(piece for message in outcome["thread"] for piece in _pieces(message))


def stored_less(before: dict[str, Outcomes], now: dict[str, Outcomes]) -> list[str]:
    """Per play, the first run whose thread lacks what the other version stored there."""
    found = []
    for play in ("killed", "saved"):
        twins = {outcome["run"]: outcome for outcome in now["saved"]}
        for one, other in zip(before[play], now[play], strict=False):
            if "thread" not in one or "thread" not in other:
                continue
            gone = _held(one) - _held(other)
            if not gone:
                continue
            said = f"{play}: at {one['run']} {', '.join(gone.elements())}"
            twin = twins.get(one["run"], {})
            kept = gone & _held(twin) if play == "killed" and "thread" in twin else Counter()
            found.append(said + (f"; its twin keeps {', '.join(kept)}" if kept else ""))
            break
    return found


__all__ = ["stored_less"]
