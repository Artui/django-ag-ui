from __future__ import annotations

from dataclasses import replace
from random import Random
from typing import Any

from tests.agent.replay.decided import DECIDED
from tests.agent.replay.host_change import HostChange
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

# ``links`` adds linked and painted pictures and edits that keep the text; ``unlogged`` is that with
# no run store, ``hosts`` that with a change a host makes, ``upgraded`` that with its first runs
# stored by 0.136.0.
MODES = ("plain", "sliding", "links", "unlogged", "hosts", "upgraded")

_NEW = ("new", "new", "two")
_EDITS = ("edit", "edit", "edit+new", "inner")
_ANY = (*_NEW, "again", "edit", "edit+new", "inner", "old+new", "whole")


class _Client:
    """What the client would hold after each run, as far as the posts decide it."""

    def __init__(self, rng: Random, *, links: bool = False) -> None:
        self.rng, self._links = rng, links
        self.prompts: dict[str | None, list[dict[str, Any]]] = {None: []}
        # The call each run left open for the person to answer.
        self.asked: dict[str | None, str | None] = {None: None}
        self._count = 0

    def _content(self, text: str) -> Any:
        """A text, or one time in two a picture with or without a caption."""
        image = {"type": "data", "value": f"aGk{'KLMN'[self._count % 4]}", "mimeType": "image/png"}
        if self._links and self.rng.random() < 0.6:
            image = {**image, "type": "url", "value": f"https://e.x/{self._count}.png"}
        file = {"type": "image", "source": image}
        return self.rng.choice([text, text, [{"type": "text", "text": text}, file], [file]])

    def new(self) -> dict[str, Any]:
        self._count += 1
        name = f"u{self._count}"
        content = self._content(f"{name} text")
        return {"id": name, "role": "user", "content": content, "metadata": {"m": name}}

    def edited(self, prompt: dict[str, Any]) -> dict[str, Any]:
        self._count += 1
        text = f"{prompt['id']} edit{self._count}"
        if self._links and self.rng.random() < 0.6:
            was = prompt["content"]
            parts = [{"text": was}] if isinstance(was, str) else was
            text = next((part["text"] for part in parts if "text" in part), text)
        return {**prompt, "content": self._content(text)}

    def post(self, kind: str, source: str | None) -> list[dict[str, Any]]:
        prompts = self.prompts[source]
        if kind in ("new", "whole"):
            return [self.new()]
        if kind == "two":
            return [self.new(), self.new()]
        if kind == "again":
            return [prompts[-1]]
        if kind == "old+new":
            return [prompts[-1], self.new()]
        edit = self.edited(self.rng.choice(prompts) if kind == "inner" else prompts[-1])
        return [edit, self.new()] if kind == "edit+new" else [edit]

    def ran(self, step: Step) -> None:
        """Note the prompts and the open call the client is left with after ``step``."""
        held = self.prompts[step.source]
        posted = [message for message in step.posted if message["role"] == "user"]
        names = [message["id"] for message in posted]
        at = next((i for i, prompt in enumerate(held) if prompt["id"] in names), len(held))
        self.prompts[step.run_id] = [*held[:at], *posted]
        calls = [word for word in step.script if word in _TOOLS]
        waits = step.script[-1] == "ask"
        self.asked[step.run_id] = f"{step.run_id}-c{len(calls)}" if waits else None


_TOOLS = ("note", "send", "draw", "ask")


def _script(rng: Random, run_id: str, *, fails: float, asks: float) -> list[str]:
    script = [rng.choice(["note", "send", "draw"]) for _ in range(rng.choice([0, 0, 1, 1, 2]))]
    if rng.random() < 0.1:
        script.insert(0, "think")
    chance = rng.random()
    if chance < fails:
        if script in ([], ["think"]) and rng.random() < 0.8:
            script.append(rng.choice(["note", "send", "draw"]))
        return [*script, "FAIL"]
    if chance < fails + asks:
        return [*script, "ask"]
    # Two runs may answer in the same words, which a match by text would take for one.
    return [*script, rng.choice([f"A-{run_id}", f"A-{run_id}", "Done"])]


def _painted(rng: Random, script: list[str]) -> list[str]:
    """``script`` with, one time in four, a picture that the model makes before its last word."""
    return [*script[:-1], "paint", script[-1]] if rng.random() < 0.25 else script


def _host_change(rng: Random, steps: list[Step]) -> tuple[int, HostChange]:
    """A change around the first killed run, of something that run began on, and its place."""
    first = next((at for at, step in enumerate(steps) if step.killed), len(steps) - 1)
    prompts = [m["id"] for step in steps[:first] for m in step.posted if m["role"] == "user"]
    answers = [step.script[-1] for step in steps[:first] if step.script[-1].startswith("A-")]
    kind = rng.choice(["add", "reword", "delete"])
    change = HostChange(kind, rng.choice([*prompts, *answers]), after=rng.random() < 0.5)
    return first + rng.choice([0, 1]), change


def make_sequence(mode: str, seed: int) -> Sequence:
    if mode == "decided":
        name, (keep, steps, _) = [*DECIDED.items()][seed]
        return Sequence(name, keep, steps)
    links = mode not in ("plain", "sliding")
    rng = Random(f"{mode}:{seed}" if links else seed)
    client = _Client(rng, links=links)
    saved, total = rng.randint(1, 2), rng.randint(3, 6)
    steps: list[Step] = []
    for index in range(total):
        run_id, last = f"r{index}", index == total - 1
        runs = [step.run_id for step in steps]
        source = None
        if runs:
            source = rng.choice(runs) if rng.random() < 0.15 else runs[-1]
        first_killed = index == saved
        if not runs:
            kind = rng.choice(["new", "two"])
        elif index < saved:
            kind = rng.choice(_NEW)
        elif first_killed:
            kind = rng.choice([*_EDITS, *_NEW])
        else:
            kind = rng.choice(_ANY)
        posted = client.post(kind, source)
        call = client.asked[source]
        # A run that waits on a question is refused without the answer, killed or not.
        if call is not None:
            answer = {"id": f"{run_id}-t", "role": "tool", "toolCallId": call, "content": "blue"}
            only = rng.random() < 0.3
            posted = [answer] if only else rng.choice([[answer, *posted], [*posted, answer]])
            kind = "answer" if only else f"answer/{kind}"
        killed = not last and (first_killed or (index > saved and rng.random() < 0.8))
        step = Step(
            run_id=run_id,
            source=source,
            kind=kind,
            posted=posted,
            whole=kind.endswith("whole"),
            script=_script(rng, run_id, fails=0.35 if killed else 0.15, asks=0.0 if last else 0.15),
            killed=killed,
        )
        if links:
            step = replace(step, script=_painted(rng, step.script))
        steps.append(step)
        client.ran(step)
    windows = {"plain": [None], "sliding": [1, 2, 4]}.get(mode, [None, 1, 2, 4])
    played: list[Step | HostChange] = [*steps]
    if mode == "hosts":
        place, change = _host_change(rng, steps)
        played.insert(place, change)
    keep = rng.choice(windows) if mode != "plain" else None
    older = rng.randint(1, len(steps) - 1) if mode == "upgraded" else 0
    return Sequence(f"{mode}:{seed}", keep, played, logs=mode != "unlogged", older=older)


__all__ = ["MODES", "make_sequence"]
