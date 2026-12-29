from __future__ import annotations

from typing import Any

import pytest
from django_spec_agents.contrib.store.models import StoredRunEvent

from tests.agent.test_a_killed_run_is_read_from_its_log import _of_a_host, _Played

pytestmark = pytest.mark.django_db(transaction=True)


def _rated(held: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "metadata": {**(m.get("metadata") or {}), "rated": 5}} for m in held]


async def test_the_metadata_that_a_host_gave_an_answer_stays() -> None:
    played = _Played()
    await played.run("r0", None, "u1", "A0")
    await played.host(_of_a_host(_rated))
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    await played.run("r2", "r1", "u3", "Done")

    [answer] = [message for message in played.thread if message.get("content") == "A0"]
    assert answer["metadata"]["rated"] == 5


async def test_a_message_of_a_subagent_in_the_logged_copy_is_not_stored_after_a_compaction() -> (
    None
):
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u2", "draw A1 KILLED")
    said = {"id": "s", "role": "assistant", "content": "of a subagent", "subagentRunId": "s1"}
    copy = await StoredRunEvent.objects.aget(
        event__name="ag_ui.thread_before_run", log__run_id="r1"
    )
    copy.event["value"]["messages"][-1:-1] = [said]
    await copy.asave()

    await played.run("r2", "r1", "u3", "Done")

    assert played.told() == "u1 A0 u2 r1-c1 =r1-c1 A1 u3 Done"


async def test_the_metadata_that_a_host_gave_a_prompt_sent_again_stays() -> None:
    played = _Played(keep=1)
    await played.run("r0", None, "u1", "A0")
    await played.run("r1", "r0", "u1", "draw A1 KILLED")
    await played.host(_of_a_host(_rated))
    await played.run("r2", "r1", "u2", "Done")

    assert played.told() == "u1 r1-c1 =r1-c1 A1 u2 Done"
    assert played.thread[0]["metadata"] == {"m": "u1", "rated": 5}
