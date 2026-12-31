from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.agent.replay.comparison import Comparison, Plays, compare
from tests.agent.replay.decided import DECIDED
from tests.agent.replay.lost_host_change import lost_host_change
from tests.agent.replay.make_sequence import MODES, make_sequence
from tests.agent.replay.told_story import told_story
from tests.agent.replay.verdict import Verdict, took

_ROOT = Path(__file__).resolve().parents[3]
_SHARDS = 4


def _git(*command: str) -> str:
    return subprocess.run(
        ["git", *command], cwd=_ROOT, check=True, capture_output=True, text=True
    ).stdout.strip()


def _released(ref: str, folder: Path) -> Path:
    """The package as it is at ``ref``, on its own: the player comes from this tree."""
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / "package.tar"
    _git("archive", "--output", str(archive), ref, "django_ag_ui")
    subprocess.run(["tar", "-xf", str(archive), "-C", str(folder)], check=True)
    return folder


def _play(package: Path, mode: str, shard: int, seeds: range, out: Path) -> Path:
    env = {
        **os.environ,
        "DJANGO_SETTINGS_MODULE": "tests.conftest_settings",
        "PYTHONPATH": os.pathsep.join([str(package), str(_ROOT)]),
        "PYDANTIC_AI_NO_BANNER": "1",
    }
    span = [str(seeds.start + shard), str(seeds.stop), str(_SHARDS)]
    command = [sys.executable, "-P", "-m", "tests.agent.replay.record", str(package), mode]
    if not out.exists():
        # Named when whole: a run cut short must not look finished to the next one.
        part = out.with_suffix(f".{os.getpid()}")
        subprocess.run([*command, *span, str(part)], cwd=out.parent, env=env, check=True)
        part.rename(out)
    return out


def _kept(ref: str, seeds: range) -> Path:
    """The folder of the plays on ``ref``, named after everything that decides them."""
    played = [file for file in Path(__file__).parent.glob("*.py") if file != Path(__file__)]
    files = [
        *sorted(file for file in played if not file.stem.startswith("test_")),
        _ROOT / "uv.lock",
    ]
    parts = [_git("rev-parse", f"{ref}^{{commit}}"), sys.version, str(seeds)]
    digest = hashlib.sha256("".join([*parts, *(file.read_text() for file in files)]).encode())
    return Path(tempfile.gettempdir()) / f"django-ag-ui-replay-{digest.hexdigest()[:16]}"


def _read(files: list[Path]) -> Plays:
    lines = [json.loads(line) for file in files for line in file.read_text().splitlines()]
    return {line.pop("name"): line for line in lines}


def _named(names: set[str]) -> str:
    ordered = sorted(names, key=lambda name: (name.split(":")[0], int(name.split(":")[1])))
    return " ".join(ordered) or "none"


def _parted(plays: Plays, names: set[str]) -> list[str]:
    groups: dict[str, set[str]] = {}
    for name in names:
        both = zip(plays[name]["killed"], plays[name]["saved"], strict=False)
        killed, saved = next(
            pair for pair in ((took(a), took(b)) for a, b in both) if len({*pair}) > 1
        )
        why = re.sub(r"Message \S+", "Message ID", f"killed {killed}; saved {saved}")
        why = re.sub(r"past r\d+", "past a run that left steps", why)
        groups.setdefault(why, set()).add(name)
    return [f"  {len(named)} {why}: {_named(named)}" for why, named in sorted(groups.items())]


def _host_changes(plays: Plays) -> list[str]:
    lost = []
    for name in sorted(name for name in plays if name.startswith("hosts:")):
        sequence = make_sequence("hosts", int(name.split(":")[1]))
        said = {play: lost_host_change(sequence, plays[name][play]) for play in plays[name]}
        lost += [f"  {name} {play}: {gone}" for play, gone in said.items() if gone]
    return lost


def _report(result: Comparison, against: str, before: Plays, now: Plays) -> str:
    lines = [f"Killed sequences against their saved twins, on {against} and now:"]
    for kind in Verdict:
        lines.append(f"  {kind}: {len(result.before[kind])}, now {len(result.now[kind])}")
    lines.append(f"Wrong on {against}: {_named(result.before[Verdict.WRONG])}")
    lines.append(f"Wrong now: {_named(result.now[Verdict.WRONG])}")
    lines.append(f"Fixed: {_named(result.fixed)}")
    lines.append(f"Right on {against}, wrong now: {_named(result.worse)}")
    lines.append(f"Storing less than on {against}, right or wrong: {_named(set(result.less))}")
    lines += [f"  {name} {'; '.join(gone)}" for name, gone in result.less.items()]
    lines.append(f"Compared on {against}, not now, which is no fix: {_named(result.lost)}")
    lines.append(
        f"Changes of a host that a later run lost on {against}: {len(_host_changes(before))}"
    )
    lines += ["Changes of a host that a later run loses now:", *(_host_changes(now) or ["  none"])]
    apart = result.now[Verdict.APART]
    lines += [
        "Not compared now, as only one of the two plays was refused a run or a resume:",
        *_parted(now, apart),
    ]
    lines.append(f"Different from {against}: {_named(set(result.changed))}")
    lines += [f"  {name} {'; '.join(found)}" for name, found in result.changed.items()]
    return "\n".join(lines)


def _story(name: str, packages: dict[str, Path], folder: Path) -> str:
    mode, seed = ("decided", [*DECIDED].index(name)) if name in DECIDED else name.split(":")
    plays = {}
    for side, package in packages.items():
        found = _read([_play(package, mode, 0, range(int(seed), int(seed) + 1), folder / side)])
        plays |= {f"{play}, {side}": found[f"{mode}:{seed}"][play] for play in ("killed", "saved")}
    ordered = dict(sorted(plays.items(), key=lambda play: play[0].split(",")[0]))
    return told_story(make_sequence(mode, int(seed)), ordered)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m tests.agent.replay")
    parser.add_argument("story", nargs="?", help="print this one, such as sliding:12")
    parser.add_argument("--against", help="a tag or commit, by default the last release's tag")
    parser.add_argument("--seeds", default="0:400", help="first:end, 0:400 by default")
    parser.add_argument("--short", action="store_true", help="0:40, in about two minutes")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--out", type=Path, help="a new folder to keep the plays in")
    options = parser.parse_args()
    against = options.against or _git("describe", "--tags", "--abbrev=0", "--match", "v*")
    seeds = range(*map(int, ("0:40" if options.short else options.seeds).split(":")))
    folder = options.out or Path(tempfile.mkdtemp(prefix="replay-"))
    folder.mkdir(parents=True, exist_ok=True)
    if options.story:
        packages = {against: _released(against, folder / "released"), "now": _ROOT}
        print(_story(options.story, packages, folder))
        return 0
    kept = _kept(against, seeds)
    packages = {"before": _released(against, kept / "released"), "now": _ROOT}
    folders = {"before": kept, "now": folder}
    jobs = [
        (packages[side], mode, shard, seeds, folders[side] / f"{side}.{mode}.{shard}.jsonl")
        for mode in MODES
        for shard in range(_SHARDS)
        for side in packages
    ]
    with ThreadPoolExecutor(options.workers) as pool:
        files = list(pool.map(lambda job: _play(*job), jobs))
    before, now = (
        _read([file for file in files if file.name.startswith(side)]) for side in packages
    )
    result = compare(before, now)
    print(_report(result, against, before, now))
    print(f"Plays kept in {kept} and {folder}")
    return 1 if result.changed else 0


if __name__ == "__main__":
    sys.exit(main())
