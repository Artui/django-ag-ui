from __future__ import annotations

import asyncio
import json
import logging
import sys
import warnings
from pathlib import Path

import django
from django.db import connection
from django.utils.module_loading import import_string

import django_ag_ui


async def _record(mode: str, seeds: range, out: Path) -> None:
    # Imported once Django has loaded its apps.
    play = import_string("tests.agent.replay.play.play")
    with out.open("w") as lines:
        for seed in seeds:
            plays = {"killed": await play(mode, seed), "saved": await play(mode, seed, kills=False)}
            lines.write(json.dumps({"name": f"{mode}:{seed}", **plays}) + "\n")


def main() -> None:
    root, mode, first, end, step, out = sys.argv[1:]
    # The wrong copy would compare a version with itself and find nothing.
    found = Path(django_ag_ui.__file__).resolve()
    if not found.is_relative_to(Path(root).resolve()):
        raise SystemExit(f"meant to play the package under {root}, found {found}")
    warnings.simplefilter("ignore")
    logging.disable(logging.CRITICAL)
    django.setup()
    connection.creation.create_test_db(verbosity=0)
    asyncio.run(_record(mode, range(int(first), int(end), int(step)), Path(out)))


if __name__ == "__main__":
    main()
