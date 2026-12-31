from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.agent import django_agui_view
from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.logged_steps import logged_steps
from django_ag_ui.agent.run_transcript import RunTranscript
from tests.agent.replay import play as player
from tests.agent.replay.__main__ import _report
from tests.agent.replay.comparison import Plays, compare
from tests.agent.replay.make_sequence import MODES
from tests.agent.replay.play_pair import play_pair
from tests.agent.replay.sequence import Sequence
from tests.agent.replay.step import Step
from tests.agent.replay.verdict import Verdict, verdict

_SEEDS = {mode: range(10) for mode in MODES}
# The faults that are left. A change that fixes one takes it out; none is added.
_WRONG: dict[str, set[int]] = {"plain": {7}, "sliding": {7}, "links": {6}, "unlogged": {6}}


async def _plays(mode: str, seeds: range | None = None) -> Plays:
    return {f"{mode}:{seed}": await play_pair(mode, seed) for seed in seeds or _SEEDS[mode]}


def _names(mode: str, seeds: set[int]) -> set[str]:
    return {f"{mode}:{seed}" for seed in seeds}


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", MODES)
async def test_a_killed_sequence_is_stored_as_its_saved_twin(mode: str) -> None:
    plays = await _plays(mode)

    same = compare(plays, plays)

    assert same.changed == {}
    assert same.now[Verdict.WRONG] == _names(mode, _WRONG.get(mode, set()))
    assert same.now[Verdict.RIGHT]


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", ["plain", "sliding", "links", "upgraded"])
async def test_a_fault_in_the_resume_of_a_killed_run_is_named(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    # In plain, 38 is the first where only the log tells what the killed run did.
    seeds = range(20, 40) if mode == "plain" else range(20)
    before = await _plays(mode, seeds)

    def no_steps_of_a_killed_run(events: Any) -> RunTranscript:
        ended = any(event["type"] in ("RUN_FINISHED", "RUN_ERROR") for event in events)
        return logged_steps(events) if ended else RunTranscript()

    monkeypatch.setattr(django_agui_view, "logged_steps", no_steps_of_a_killed_run)
    result = compare(before, await _plays(mode, seeds))

    assert result.changed
    said = [line for lines in result.changed.values() for line in lines]
    assert all(line.startswith("killed: ") for line in said)
    assert result.worse


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("mode", MODES)
async def test_a_fault_in_every_resume_is_named_though_the_twins_agree(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await _plays(mode)
    whole = AgentSession._prior_messages
    monkeypatch.setattr(AgentSession, "_prior_messages", lambda self: whole(self)[:-1])

    result = compare(before, await _plays(mode))

    assert result.now[Verdict.RIGHT] & result.changed.keys()


def _ran(run: str, *said: str, took: str = "ran") -> dict[str, Any]:
    thread = [{"role": "user", "content": text} for text in said]
    return {"run": run, "took": took, "read": [], "strange": [], "thread": thread}


def test_a_run_refused_in_one_play_only_parts_them() -> None:
    refused = _ran("r2", took="refused 400")

    assert verdict([_ran("r1", "a"), refused], [_ran("r1", "a"), _ran("r2", "b")]) is Verdict.APART
    # What was stored before they part still counts.
    assert verdict([_ran("r1", "x"), refused], [_ran("r1", "a"), _ran("r2")]) is Verdict.WRONG


@pytest.mark.parametrize(
    ("fact", "value"),
    [("took", "refused 404"), ("thread", []), ("strange", [0]), ("read", [["text", "b"]])],
)
@pytest.mark.parametrize("play_", ["killed", "saved"])
def test_each_fact_that_differs_is_named_with_its_run(play_: str, fact: str, value: Any) -> None:
    plays = {"killed": [_ran("r1", "a")], "saved": [_ran("r1", "a")]}
    now = {**plays, play_: [{**_ran("r1", "a"), fact: value}]}

    (found,) = compare({"plain:1": plays}, {"plain:1": now}).changed["plain:1"]

    assert found.startswith(f"{play_}: ")
    assert found.endswith(" at r1")


def test_a_play_that_ends_early_is_named() -> None:
    whole = {"killed": [_ran("r1"), _ran("r2")], "saved": [_ran("r1"), _ran("r2")]}
    short = {**whole, "killed": [_ran("r1")]}

    changed = compare({"plain:1": whole}, {"plain:1": short}).changed

    assert changed == {"plain:1": ["killed: played to r2, now r1"]}


def test_a_fix_and_a_new_fault_do_not_cancel_out() -> None:
    right = {"killed": [_ran("r1", "a")], "saved": [_ran("r1", "a")]}
    wrong = {"killed": [_ran("r1", "x")], "saved": [_ran("r1", "a")]}

    result = compare({"plain:1": right, "plain:2": wrong}, {"plain:1": wrong, "plain:2": right})

    assert (result.worse, result.fixed) == ({"plain:1"}, {"plain:2"})


def test_a_wrong_sequence_that_can_no_longer_be_compared_is_no_fix() -> None:
    saved = [_ran("r1", "a")]
    wrong = {"killed": [_ran("r1", "x")], "saved": saved}
    apart = {"killed": [_ran("r1", took="refused 400")], "saved": saved}

    result = compare({"plain:1": wrong}, {"plain:1": apart})

    assert (result.fixed, result.lost) == (set(), {"plain:1"})


@pytest.mark.django_db(transaction=True)
async def test_the_twin_leaves_out_a_run_that_left_nothing_to_resume() -> None:
    pair = await play_pair("upgraded", 25)

    assert [outcome.get("passed") for outcome in pair["killed"]].count(["r1"]) == 1
    (left_out,) = (outcome for outcome in pair["saved"] if outcome["run"] == "r1")
    assert left_out == {"run": "r1", "took": "ran"}
    assert not any("refused" in outcome for outcome in pair["killed"])
    assert verdict(pair["killed"], pair["saved"]) is not Verdict.APART


def _asks_and_is_killed(older: int) -> Sequence:
    prompt = {"id": "u1", "role": "user", "content": "u1", "metadata": {"m": "u1"}}
    answer = {"id": "r1-t", "role": "tool", "toolCallId": "r0-c1", "content": "blue"}
    asks = Step("r0", None, "new", [prompt], whole=False, script=["ask"], killed=True)
    more = {"id": "u2", "role": "user", "content": "u2", "metadata": {"m": "u2"}}
    told = Step(
        "r1", "r0", "answer/new", [answer, more], whole=False, script=["Done"], killed=False
    )
    return Sequence("plain:0", None, [asks, told], older=older)


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(("refuses", "older"), [(True, 0), (True, 1), (False, 0)])
async def test_a_resume_refused_only_because_the_run_was_killed_is_listed(
    refuses: bool, older: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(player, "make_sequence", lambda *_: _asks_and_is_killed(older))

    async def never(*_args: Any) -> bool:
        return False

    if refuses:
        monkeypatch.setattr(django_agui_view.DjangoAGUIView, "_was_killed", never)
    plays = {"plain:0": await play_pair("plain", 0)}

    result = compare(plays, plays)

    assert "thread" in plays["plain:0"]["saved"][0]
    (named,) = (kind for kind in Verdict if result.now[kind])
    assert named is (Verdict.APART if refuses else Verdict.RIGHT)
    why = "  1 killed ran past a run that left steps; saved ran: plain:0"
    assert (why in _report(result, "v0", plays, plays).splitlines()) is refuses


def test_a_resume_refused_in_both_plays_does_not_part_them() -> None:
    past = {**_ran("r2", "a"), "refused": ["r1"]}

    assert verdict([past], [past]) is Verdict.RIGHT
    assert verdict([past], [_ran("r2", "a")]) is Verdict.APART


def test_versions_that_played_other_sequences_are_not_compared() -> None:
    right = {"killed": [_ran("r1", "a")], "saved": [_ran("r1", "a")]}

    with pytest.raises(ValueError, match="not the same sequences"):
        compare({"plain:1": right}, {"plain:2": right})


@pytest.mark.parametrize("kept", [True, False])
def test_a_wrong_sequence_that_stores_less_than_before_is_named(kept: bool) -> None:
    saved = [_ran("r1", "a", "b", *["c"] * kept)]
    before = {"killed": [_ran("r1", "a", "c")], "saved": saved}
    now = {"killed": [_ran("r1", "a")], "saved": saved}

    result = compare({"plain:1": before}, {"plain:1": now})

    assert (result.worse, result.now[Verdict.WRONG]) == (set(), {"plain:1"})
    said = "killed: at r1 prompt c" + "; its twin keeps prompt c" * kept
    assert result.less == {"plain:1": [said]}
    assert compare({"plain:1": now}, {"plain:1": before}).less == {}


def test_a_saved_run_that_stores_less_is_named() -> None:
    before, now = ([_ran("r1", *said)] for said in (("a", "a"), ("a",)))

    result = compare(
        {"plain:1": {"killed": before, "saved": before}},
        {"plain:1": {"killed": now, "saved": now}},
    )

    assert result.now[Verdict.RIGHT] == {"plain:1"}
    assert result.less["plain:1"][1] == "saved: at r1 prompt a"


def _prompt(text: str, picture: str) -> dict[str, Any]:
    source = {"type": "data", "value": picture}
    content = [{"type": "text", "text": text}, {"type": "image", "source": source}]
    return {"role": "user", "metadata": {"m": "u1"}, "content": content}


@pytest.mark.parametrize(
    ("message", "less", "said"),
    [
        (
            {"role": "user", "metadata": {"m": "u1"}, "content": [{"type": "image"}]},
            {"role": "user", "metadata": {"m": "u1"}, "content": "u1 text"},
            "image of u1",
        ),
        (
            _prompt("u1 text", "aGkN"),
            _prompt("u1 text", "aGkM"),
            "image aGkN of u1",
        ),
        (
            _prompt("u1 edit2", "aGkN"),
            _prompt("u1 text", "aGkN"),
            "text 'u1 edit2' of u1",
        ),
        (
            {"role": "assistant", "content": "Done", "toolCalls": [{"id": "c1"}, {"id": "c2"}]},
            {"role": "assistant", "content": "", "toolCalls": [{"id": "c2"}]},
            "call c1, assistant Done",
        ),
        (
            {"role": "tool", "toolCallId": "c1", "content": "blue"},
            {"role": "tool", "toolCallId": "c2", "content": "blue"},
            "result c1",
        ),
        (
            {"role": "reasoning", "content": "hm"},
            {"role": "assistant", "content": "hm"},
            "reasoning hm",
        ),
    ],
)
def test_each_part_of_a_message_that_goes_is_named(
    message: dict[str, Any], less: dict[str, Any], said: str
) -> None:
    before, now = ([{**_ran("r1"), "thread": [one]}] for one in (message, less))

    result = compare(
        {"plain:1": {"killed": before, "saved": now}}, {"plain:1": {"killed": now, "saved": now}}
    )

    assert result.less == {"plain:1": [f"killed: at r1 {said}"]}
