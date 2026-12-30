from __future__ import annotations

from itertools import zip_longest
from typing import Any

from tests.agent.replay.host_change import HostChange
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

Outcomes = list[dict[str, Any]]


def _content(content: Any) -> str:
    if not isinstance(content, list):
        return str(content or "")
    return " ".join(part.get("text") or f"[{part['type']}]" for part in content)


def _message(message: dict[str, Any]) -> str:
    role, said = message["role"], message.get("content")
    if role == "user":
        name = (message.get("metadata") or {}).get("m", "")
        text = _content(said)
        return text if text.startswith(name) else f"{name} {text}"
    if role == "tool":
        return f"  result {message['toolCallId']}"
    if role == "activity":
        queued = [_content(held.get("content")) for held in said.get("messages") or ()]
        return " ".join(["  " + message["activityType"].split(".")[-1], *queued])
    calls = [f"calls {call['id']}" for call in message.get("toolCalls") or ()]
    return " ".join([f"  {role}:", *filter(None, [_content(said)]), *calls])


def _step(step: Step | HostChange) -> str:
    if isinstance(step, HostChange):
        return f"The host saves the thread: {step}"
    posted = [_message(message).strip() for message in step.posted]
    whole = "its whole thread, then " if step.whole else ""
    source = f"resumes {step.source}" if step.source else "starts"
    killed = ", and its worker is killed" if step.killed else ""
    return f"{step.run_id} {source} and posts {whole}{'; '.join(posted)}\n   the model: " + (
        f"{', '.join(step.script)}{killed}"
    )


def told_story(sequence: Sequence, plays: dict[str, Outcomes]) -> str:
    """Each step of ``sequence`` and, a column a play, the thread it left in the store."""
    window = "no compaction" if sequence.keep is None else f"a window of {sequence.keep} messages"
    logs = "a run store" if sequence.logs else "no run store"
    lines = [f"{sequence.name}: {window}, {logs}"]
    width = 34
    for at, step in enumerate(sequence.steps):
        lines += ["", _step(step)]
        ran = {name: play[at] if at < len(play) else {} for name, play in plays.items()}
        lines.append(" | ".join(f"{name:{width}}" for name in ran).rstrip())
        took = [str(one.get("took", "not played")) for one in ran.values()]
        lines.append(" | ".join(f"{said[:width]:{width}}" for said in took).rstrip())
        columns = [[*map(_message, one.get("left") or ())] for one in ran.values()]
        for row in zip_longest(*columns, fillvalue=""):
            lines.append(" | ".join(f"{said[:width]:{width}}" for said in row).rstrip())
    return "\n".join(lines)


__all__ = ["told_story"]
