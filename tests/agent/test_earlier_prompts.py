from __future__ import annotations

import base64
from collections.abc import Mapping
from types import SimpleNamespace

from ag_ui.core import ImagePart, InputContentDataSource, UserMessage

from django_ag_ui.agent.earlier_prompts import earlier_prompts
from django_ag_ui.agent.thread_before_run import ThreadBeforeRun


def _picture(prompt: str, shown: bytes) -> UserMessage:
    data = base64.b64encode(shown).decode()
    source = InputContentDataSource(value=data, mime_type="image/png")
    return UserMessage(id=prompt, content=[ImagePart(source=source)])


async def test_a_picture_that_an_edit_replaced_is_not_taken_from_an_earlier_queue() -> None:
    queues = {
        "r1": {"u2": _picture("u2", b"two"), "u3": _picture("u3", b"replaced")},
        "r2": {"u3": _picture("u3", b"three")},
    }
    lost = [_picture("u2", b"two"), _picture("u3", b"three")]

    async def queued(run_id: str) -> Mapping[str, UserMessage]:
        return queues[run_id]

    async def latest_snapshot(*, run_id: str) -> SimpleNamespace:
        return SimpleNamespace(messages=[], parent_run_id={"r2": "r1"}.get(run_id))

    _, sent = await earlier_prompts(
        SimpleNamespace(latest_snapshot=latest_snapshot),
        [],
        ThreadBeforeRun.entry(lost)["value"]["cut"].items(),
        queued=queued,
        parent="r2",
        saved_by="r0",
    )

    assert sent == {message.id: message for message in lost}
