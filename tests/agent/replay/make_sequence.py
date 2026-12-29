from __future__ import annotations

from random import Random
from typing import Any

from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step

MODES = ("plain", "sliding")

_NEW = ("new", "new", "two")
_EDITS = ("edit", "edit", "edit+new", "inner")
_ANY = (*_NEW, "again", "edit", "edit+new", "inner", "old+new", "whole")


class _Client:
    """What the client would hold after each run, as far as the posts decide it."""

    def __init__(self, rng: Random) -> None:
        self.rng = rng
        self.prompts: dict[str | None, list[dict[str, Any]]] = {None: []}
        # The call each run left open for the person to answer.
        self.asked: dict[str | None, str | None] = {None: None}
        self._count = 0

    def _content(self, text: str) -> Any:
        """A text, or one time in two a picture with or without a caption."""
        image = {"type": "data", "value": f"aGk{'KLMN'[self._count % 4]}", "mimeType": "image/png"}
        file = {"type": "image", "source": image}
        return self.rng.choice([text, text, [{"type": "text", "text": text}, file], [file]])

    def new(self) -> dict[str, Any]:
        self._count += 1
        name = f"u{self._count}"
        content = self._content(f"{name} text")
        return {"id": name, "role": "user", "content": content, "metadata": {"m": name}}

    def edited(self, prompt: dict[str, Any]) -> dict[str, Any]:
        self._count += 1
        content = self._content(f"{prompt['id']} edit{self._count}")
        return {**prompt, "content": content}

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


def make_sequence(mode: str, seed: int) -> Sequence:
    rng = Random(seed)
    client = _Client(rng)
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
        steps.append(step)
        client.ran(step)
    keep = rng.choice([1, 2, 4]) if mode == "sliding" else None
    return Sequence(name=f"{mode}:{seed}", keep=keep, steps=steps)


__all__ = ["MODES", "make_sequence"]
