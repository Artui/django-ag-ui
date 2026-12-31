from __future__ import annotations

from typing import Any

from tests.agent.replay.play import play


async def play_pair(mode: str, seed: int) -> dict[str, list[dict[str, Any]]]:
    killed = await play(mode, seed)
    # The client went on as if a killed run that left nothing to resume had not been.
    saved = {outcome["run"] for outcome in killed if "thread" in outcome}
    passed = {run for outcome in killed for run in outcome.get("passed", ())}
    refused = {run for outcome in killed for run in outcome.get("refused", ())}
    skipped = passed - saved - refused
    return {"killed": killed, "saved": await play(mode, seed, kills=False, skipped=skipped)}


__all__ = ["play_pair"]
