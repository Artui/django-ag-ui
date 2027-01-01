from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.persistence.types.child_lineage_record import ChildLineageRecord
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.thread_ref import ThreadRef

from tests.agent.test_headless_runner import _server
from tests.authed_request_factory import AuthedAsyncRequestFactory
from tests.plain_store import PlainStore
from tests.stored_messages import load_messages

pytestmark = pytest.mark.django_db(transaction=True)

_HELLO = {"id": "u1", "role": "user", "content": "hello"}


async def _nothing() -> None: ...


async def _put(message: dict[str, Any]) -> None:
    request = AuthedAsyncRequestFactory().get("/")
    await DefaultConversationStore().save(Conversation("t1", [message]), request=request)


def _said(content: str) -> dict[str, Any]:
    return {**_HELLO, "content": content}


async def _linked(
    monkeypatch: pytest.MonkeyPatch,
    meanwhile: Callable[[], Awaitable[Any]],
    store: Any = None,
    *,
    then: tuple[Callable[[], Awaitable[Any]], ...] = (),
    **links: Any,
) -> Any:
    """What ``t1`` is linked as; ``meanwhile`` and each of ``then`` follow a read of the link."""
    load = DefaultConversationStore.load
    waiting = [meanwhile, *then]

    async def loads(self: Any, thread_id: str, *, request: Any) -> Any:
        found = await load(self, thread_id, request=request)
        if waiting:
            monkeypatch.setattr(DefaultConversationStore, "load", load)
            await waiting.pop(0)()
            if waiting:
                monkeypatch.setattr(DefaultConversationStore, "load", loads)
        return found

    monkeypatch.setattr(DefaultConversationStore, "load", loads)
    server = _server(conversation_store=store or DefaultConversationStore())
    given = {"parent": None, "lineage": None, "routine_id": None, **links}
    return await server._link(AuthedAsyncRequestFactory().get("/"), "t1", **given)


async def test_a_thread_deleted_while_it_is_linked_does_not_get_its_messages_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    gone = StoredConversation.objects.all().adelete

    linked = await _linked(monkeypatch, gone, parent=ThreadRef("p1", "helper"))

    assert (linked.messages, await load_messages("t1")) == ([], [])
    assert (await StoredConversation.objects.aget()).parent_thread_id == "p1"


async def test_a_thread_deleted_while_it_is_linked_keeps_the_bounds_of_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lineage = ChildLineageRecord(ThreadRef("p1", "helper"), 1, ["lookup"])
    await _put(_HELLO)
    await StoredConversation.objects.aupdate(lineage=lineage.to_json())
    gone = StoredConversation.objects.all().adelete

    linked = await _linked(monkeypatch, gone, routine_id="7")

    assert (linked.lineage, linked.messages) == (lineage, [])
    assert (await StoredConversation.objects.aget()).lineage == lineage.to_json()


async def test_a_message_saved_while_the_thread_is_linked_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    said = {**_HELLO, "content": "reworded"}

    linked = await _linked(monkeypatch, lambda: _put(said), routine_id="7")

    assert (linked.messages, await load_messages("t1")) == ([said], [said])
    assert (await StoredConversation.objects.aget()).routine_id == "7"


async def test_an_unlink_while_the_thread_is_linked_is_not_undone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    await StoredConversation.objects.aupdate(parent_thread_id="p1", parent_scope="helper")

    async def unlinks() -> None:
        request = AuthedAsyncRequestFactory().get("/")
        await DefaultConversationStore().unlink_parent("t1", request=request)

    await _linked(monkeypatch, unlinks, routine_id="7")

    row = await StoredConversation.objects.aget()
    assert (row.parent_thread_id, row.routine_id) == (None, "7")


@pytest.mark.parametrize("store", [DefaultConversationStore, PlainStore])
async def test_a_link_keeps_the_links_it_is_not_given(
    monkeypatch: pytest.MonkeyPatch, store: Any
) -> None:
    await _put(_HELLO)
    parent, lineage = (
        ThreadRef("p1", "helper"),
        ChildLineageRecord(ThreadRef("p1", "helper"), 1, None),
    )
    await _linked(monkeypatch, _nothing, store(), parent=parent, lineage=lineage)

    linked = await _linked(monkeypatch, _nothing, store(), routine_id="7")

    assert (linked.parent, linked.lineage, linked.routine_id) == (parent, lineage, "7")
    assert linked.messages == await load_messages("t1") == [_HELLO]
    row = await StoredConversation.objects.aget()
    assert (row.parent_thread_id, row.routine_id) == ("p1", "7")


async def test_an_edit_then_a_delete_while_it_is_linked_leaves_no_old_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    gone = StoredConversation.objects.all().adelete

    linked = await _linked(
        monkeypatch, lambda: _put(_said("reworded")), then=(gone,), routine_id="7"
    )

    assert (linked.messages, await load_messages("t1")) == ([], [])
    assert (await StoredConversation.objects.aget()).routine_id == "7"


async def test_a_second_edit_while_the_thread_is_linked_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    again = _said("again")

    linked = await _linked(
        monkeypatch,
        lambda: _put(_said("reworded")),
        then=(lambda: _put(again),),
        routine_id="7",
    )

    assert (linked.messages, await load_messages("t1")) == ([again], [again])
    assert (await StoredConversation.objects.aget()).routine_id == "7"


async def test_a_thread_that_changes_at_every_try_is_not_written_over(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _put(_HELLO)
    edits = [lambda n=n: _put(_said(f"edit {n}")) for n in range(3)]

    with pytest.raises(RuntimeError, match="'t1' changed at every try"):
        await _linked(monkeypatch, edits[0], then=tuple(edits[1:]), routine_id="7")

    assert await load_messages("t1") == [_said("edit 2")]
    assert (await StoredConversation.objects.aget()).routine_id is None


class _NeverMatches(DefaultConversationStore):
    """A store whose ``load`` answers other than what is stored, so no conditional save holds."""

    async def load(self, thread_id: str, *, request: Any) -> Conversation | None:
        found = await super().load(thread_id, request=request)
        if found is None:
            return None
        return dataclasses.replace(found, messages=[*found.messages, _said("shown")])


async def test_a_store_whose_conditional_save_cannot_hold_is_still_linked() -> None:
    await _put(_HELLO)
    server = _server(conversation_store=_NeverMatches())
    request = AuthedAsyncRequestFactory().get("/")

    linked = await server._link(request, "t1", None, None, "7")

    assert linked.routine_id == "7"
    assert (await StoredConversation.objects.aget()).routine_id == "7"
