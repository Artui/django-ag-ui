from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents import X_CONFIRM_KEY
from pydantic_ai.exceptions import ApprovalRequired

from tests.agent.test_a_resume_that_answers_an_open_call import _asks
from tests.agent.test_an_approval_of_a_call_that_asks_again import _ASKED, _YES, _Confirms, _posted
from tests.agent.test_an_approval_posted_with_the_whole_thread import _MOUNTS, _each_mount
from tests.agent.test_resumed_history_through_the_view import _user, _user_named

pytestmark = pytest.mark.django_db(transaction=True)

_PHRASE = "Purge the old records?"
_PROMPTS = {"confirm": _PHRASE, "look": "Look?"}

_REPLIED = [_user("u0", "hello"), {"id": "a0", "role": "assistant", "content": "Hello."}]

_each_step_store = pytest.mark.parametrize("mount", ["steps", "both", "steps-unsaved"])


async def _asked(
    settings: Any, mount: str, *, prompts: dict[str, str] = _PROMPTS, again: Any = None
) -> tuple[_Confirms, list[dict[str, Any]]]:
    """A thread whose call is held for the first time, and what the client was asked."""
    settings.DJANGO_AG_UI = {"APPROVAL_PROMPTS": prompts}
    thread = _Confirms(await _user_named("approver"), **_MOUNTS[mount])
    thread.again = again or thread.again
    frames = await thread.post("first", _ASKED)
    return thread, frames[-1]["outcome"]["interrupts"]


def _phrases(interrupts: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
    return [(i["toolCallId"], (i.get("metadata") or {}).get(X_CONFIRM_KEY)) for i in interrupts]


async def _approved(thread: _Confirms, *messages: Any, **options: Any) -> list[tuple[str, Any]]:
    """What the client is asked after approving a call that asks again."""
    frames = await thread.post("second", *messages, answers=[_YES], **options)
    assert thread.ran == ["old"]
    return _phrases(frames[-1]["outcome"]["interrupts"])


@_each_mount
async def test_a_post_of_the_whole_thread_is_asked_with_the_phrase_again(
    settings: Any, mount: str
) -> None:
    thread, first = await _asked(settings, mount)
    assert _phrases(first) == [("c-1", _PHRASE)]

    assert await _approved(thread, *_REPLIED, *_posted()) == [("c-1", _PHRASE)]


@_each_step_store
async def test_a_resume_is_asked_with_the_phrase_again(settings: Any, mount: str) -> None:
    thread, first = await _asked(settings, mount)
    assert _phrases(first) == [("c-1", _PHRASE)]

    assert await _approved(thread, source="first") == [("c-1", _PHRASE)]


@_each_step_store
async def test_a_resume_takes_the_name_the_server_holds_over_a_posted_one(
    settings: Any, mount: str
) -> None:
    thread, _ = await _asked(settings, mount)
    other = _asks("c-1", "look", {})

    assert await _approved(thread, other, source="first") == [("c-1", _PHRASE)]


@pytest.mark.parametrize("source", [None, "first"], ids=["whole-thread", "resume"])
async def test_the_tools_own_phrase_wins_on_the_second_request(
    settings: Any, source: str | None
) -> None:
    own = ApprovalRequired(metadata={X_CONFIRM_KEY: "Purge them for good?"})
    thread, _ = await _asked(settings, "steps", again=own)
    messages = [] if source else _posted()

    asked = await _approved(thread, *messages, source=source)

    assert asked == [("c-1", "Purge them for good?")]


@pytest.mark.parametrize("source", [None, "first"], ids=["whole-thread", "resume"])
async def test_a_tool_with_no_entry_is_asked_with_no_phrase_again(
    settings: Any, source: str | None
) -> None:
    thread, first = await _asked(settings, "steps", prompts={"look": "Look?"})
    assert _phrases(first) == [("c-1", None)]
    messages = [] if source else _posted()

    assert await _approved(thread, *messages, source=source) == [("c-1", None)]
