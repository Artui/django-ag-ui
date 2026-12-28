from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.models.function import DeltaToolCall

from tests.agent.test_a_prompt_of_a_run_killed_before_its_save import _sliding
from tests.agent.test_a_resume_keeps_the_stored_turns import _KilledStore
from tests.agent.test_a_resume_shows_only_what_its_run_read import _AddsAPrompt
from tests.agent.test_every_prompt_of_a_resumed_run_is_kept import (
    _DOWN,
    _OTHER_PNG,
    _captioned,
    _image,
    _prompt,
    _run,
    _view,
)
from tests.agent.test_resumed_history_through_the_view import _row, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_THIRD_PNG = "dGhpcmQ="
_LAST = _prompt("u9", "last")
_SEND = {0: DeltaToolCall(name="send", json_args="{}", tool_call_id="c1")}
_LINK = {"type": "url", "value": "https://example.com/a.pdf"}


class _Runs:
    """Runs of one thread, numbered from 0: a killed one is never saved."""

    def __init__(self, view: Any, store: _KilledStore) -> None:
        self._view, self._store, self._made = view, store, 0

    async def __call__(self, *posted: Any, after: int | None = None, killed: bool = False) -> None:
        self._store.killed = killed
        source = None if after is None else f"r{after}"
        await _run(self._view, f"r{self._made}", *posted, source=source)
        self._made += 1

    def thread(self) -> list[Any]:
        """Each prompt of the stored thread as its id and content, and what each answer says."""
        rows = [(message["id"], message) for message in _row(self._store)]
        asked = {name for name, message in rows if message["role"] == "user"}
        said = [(name, m.get("content")) for name, m in rows]
        said = [one for one in said if one[0] in asked or one[1] and isinstance(one[1], str)]
        return [one if one[0] in asked else one[1] for one in said]


async def _runs(
    strategy: Any,
    *more: Any,
    down: int | None = None,
    calls: int | None = None,
    first: Any = (),
    logged: bool = True,
) -> _Runs:
    """A thread whose run ``down`` gets no answer, and whose run ``calls`` calls a tool first."""
    store = _KilledStore()
    answers: list[Any] = [_DOWN if at == down else f"answer {at}" for at in range(9)]
    answers[: len(first)] = first
    if calls is not None:
        answers.insert(calls, _SEND)
    capabilities = [*more, strategy, CompactionThreshold(tokens=15)]
    view = _view(
        await _user_named("sender"),
        store,
        *answers,
        capabilities=capabilities,
        **({"run_store": DefaultRunStore()} if logged else {}),
    )
    return _Runs(view, store)


def _told(*prompts: dict[str, Any]) -> list[Any]:
    return [(prompt["id"], prompt["content"]) for prompt in prompts]


async def test_a_killed_picture_that_a_later_run_replaced_stays_out_of_the_thread() -> None:
    run = await _runs(_sliding(1), down=1)
    again, beside = _prompt("u2", [_image(_THIRD_PNG)]), _prompt("u4", "beside")
    await run(_prompt("u2", "a first one"))
    await run(_prompt("u3", [_image()]), after=0, killed=True)
    await run(again, beside, after=1, killed=True)
    await run(_LAST, after=2)

    assert run.thread() == [*_told(again, beside), "answer 2", *_told(_LAST), "answer 3"]


async def test_a_stored_picture_that_an_edit_replaced_stays_out_beside_a_killed_one() -> None:
    run = await _runs(_sliding(3), calls=2)
    edited, picture = _prompt("u1", "edited"), _prompt("u4", [_image(_OTHER_PNG)])
    again = _prompt("u3", "three, edited to be longer")
    await run(_prompt("u1", "one"), _prompt("u2", [_image()]))
    await run(edited, after=0)
    await run(_prompt("u3", "three"), after=1)
    await run(picture, again, after=2, killed=True)
    await run(_LAST, after=3)

    assert run.thread() == [
        *_told(edited),
        "answer 1",
        *_told(picture, again),
        "answer 3",
        *_told(_LAST),
        "answer 4",
    ]


async def test_a_stored_text_that_another_branch_replaced_stays_out_after_a_killed_run() -> None:
    run = await _runs(_sliding(1))
    ahead, third = _prompt("u5", "ahead"), _prompt("u1", [_image(_THIRD_PNG)])
    killed = _prompt("u8", "a killed one")
    await run(_prompt("u1", [_image()]), _prompt("u2", "two"))
    await run(_prompt("u2", "two, edited to be longer"), after=0)
    await run(ahead, _prompt("u1", [_image(_OTHER_PNG)]), after=0, killed=True)
    await run(third, after=2)
    await run(killed, after=3, killed=True)
    await run(_LAST, after=4)

    assert run.thread() == [
        *_told(ahead, third),
        "answer 3",
        *_told(killed),
        "answer 4",
        *_told(_LAST),
        "answer 5",
    ]


async def test_a_run_from_before_a_prompt_was_sent_again_keeps_the_answer_it_went_on_from() -> None:
    run = await _runs(_sliding(1), calls=1)
    first, killed = _prompt("u1", "a first prompt"), _prompt("u7", "from the first run")
    await run(first)
    again = _prompt("u1", [_image()]), _prompt("u2", [_image(_OTHER_PNG)])
    await run(*again, after=0, killed=True)
    await run(_prompt("u4", "from the killed run"), after=1)
    await run(killed, after=0, killed=True)
    await run(_LAST, after=3)

    thread = run.thread()
    assert thread[:2] == [*_told(first), "answer 0"]
    assert thread[-4:] == [*_told(killed), "answer 3", *_told(_LAST), "answer 4"]


@pytest.mark.parametrize(
    "content",
    [
        [
            {"type": "text", "text": "look"},
            {
                "type": "document",
                "source": {**_LINK, "mimeType": "application/pdf"},
                "metadata": {"filename": "a.pdf"},
            },
        ],
        [{"type": "text", "text": "look"}],
        [{"type": "text", "text": "look"}, {"type": "document", "source": _LINK}],
    ],
    ids=["metadata", "one-text-part", "no-mime-type"],
)
@pytest.mark.parametrize("down", [2, None], ids=["unanswered", "answered"])
async def test_a_prompt_of_a_killed_run_is_stored_as_it_was_sent(content: Any, down: Any) -> None:
    run = await _runs(_sliding(1), down=down)
    one, two, sent = (
        _prompt("u1", "one"),
        _prompt("u2", "two, a longer one"),
        _prompt("u3", content),
    )
    await run(one)
    await run(two, after=0)
    await run(sent, after=1, killed=True)
    await run(_LAST, after=2)

    assert run.thread() == [
        *_told(one),
        "answer 0",
        *_told(two),
        "answer 1",
        *_told(sent),
        *([] if down else ["answer 2"]),
        *_told(_LAST),
        "answer 3",
    ]


async def test_a_picture_that_a_second_killed_run_replaced_stays_out_of_the_thread() -> None:
    run = await _runs(_sliding(1), down=2)
    linked = {"type": "url", "value": "https://example.com/a.png", "mimeType": "image/png"}
    picture, two = _prompt("u4", [_image()]), _prompt("u2", "two, a longer one")
    await run(_prompt("u1", "one"))
    beside = _prompt("u5", [{"type": "image", "source": linked}])
    await run(picture, beside, two, after=0, killed=True)
    await run(picture, after=1, killed=True)
    await run(_LAST, after=2)

    assert "u5" not in [one[0] for one in run.thread() if isinstance(one, tuple)]


async def test_a_stored_text_part_sent_again_to_a_killed_run_is_stored_as_it_was_sent() -> None:
    run = await _runs(_sliding(1), calls=1)
    first = _prompt("u1", [{"type": "text", "text": "one"}])
    await run(first, _prompt("u2", "two"))
    await run(first, after=0, killed=True)
    await run(_LAST, after=1)

    thread = run.thread()
    assert thread[:2] == [*_told(first), "sent"]
    assert thread[-3:] == ["answer 1", *_told(_LAST), "answer 2"]


async def test_a_prompt_whose_answer_an_edit_dropped_does_not_show_that_answer_again() -> None:
    run = await _runs(_sliding(1), down=2)
    one, edited = _prompt("u1", "one"), _prompt("u4", "four, edited to be longer")
    await run(one)
    await run(_prompt("u4", "four"), _prompt("u5", "five"), after=0)
    await run(edited, after=1)
    await run(_LAST, after=2)

    assert run.thread() == [*_told(one), "answer 0", *_told(edited, _LAST), "answer 3"]


async def test_what_a_killed_run_did_leaves_with_the_stored_prompt_it_was_sent_again() -> None:
    called = [
        {0: DeltaToolCall(name="note", json_args="{}", tool_call_id=f"n{at}")} for at in "134"
    ]
    steps = ["answer 0", called[0], _DOWN, "answer 2", called[1], "answer 3", called[2], "answer 4"]
    run = await _runs(_sliding(1), first=steps)
    stored, ahead = _prompt("u1", _captioned("one")), _prompt("u6", [_image(_THIRD_PNG)])
    await run(stored, _prompt("u2", "two"))
    await run(
        _prompt("u1", _captioned("one, edited")), _prompt("u3", "three"), after=0, killed=True
    )
    await run(_prompt("u2", [_image()]), after=0)
    await run(_prompt("u5", [_image(_OTHER_PNG)]), stored, after=2, killed=True)
    await run(ahead, stored, after=3)

    assert run.thread() == [*_told(ahead, stored), "noted", "answer 4"]


async def test_an_edit_sent_to_a_killed_run_keeps_its_answer_where_a_host_adds_a_prompt() -> None:
    run = await _runs(_sliding(1), _AddsAPrompt(), down=1)
    one, edited = _prompt("u1", "one"), _prompt("u9", "nine, edited to be longer")
    await run(one)
    await run(_prompt("u9", "nine"), _prompt("u7", "seven"), after=0)
    await run(edited, after=1, killed=True)
    await run(_prompt("u11", "last"), after=2)

    answers = [one for one in run.thread() if isinstance(one, str)]
    assert answers == ["answer 0", "answer 2", "answer 3"]


def _called(name: str) -> dict[int, DeltaToolCall]:
    return {0: DeltaToolCall(name="note", json_args="{}", tool_call_id=name)}


async def test_what_a_run_did_stays_where_only_a_prompt_that_left_the_thread_stands_above_it() -> (
    None
):
    steps = ["answer 0", "answer 1", "answer 2", _called("n3"), "answer 3", _DOWN]
    run = await _runs(_sliding(1), first=steps, logged=False)
    again = _prompt("u1", _captioned("one, edited"))
    await run(_prompt("u1", "one"))
    await run(_prompt("u2", "two, a longer one"), after=0)
    await run(_prompt("u3", "three, a longer one"), after=1)
    await run(again, after=2)
    await run(again, after=3)
    await run(_LAST, after=3)

    assert run.thread()[:3] == [*_told(again), "noted", "answer 3"]


async def test_what_a_run_did_is_shown_once_where_its_own_prompt_is_stored_too() -> None:
    steps = ["answer 0", _called("n1"), "answer 1", _SEND, "answer 2"]
    run = await _runs(_sliding(1), first=steps, logged=False)
    again, third = _prompt("u2", _captioned("two")), _prompt("u5", "five, a longer one")
    await run(_prompt("u2", "two"), _prompt("u1", "one"))
    await run(again, after=0)
    await run(third, after=1)
    await run(_LAST, after=2)

    assert run.thread() == [
        *_told(again),
        "noted",
        "answer 1",
        *_told(third),
        "sent",
        "answer 2",
        *_told(_LAST),
        "answer 5",
    ]
