from __future__ import annotations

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


async def _linked(
    monkeypatch: pytest.MonkeyPatch,
    meanwhile: Callable[[], Awaitable[Any]],
    store: Any = None,
    **links: Any,
) -> Any:
    """What ``t1`` is linked as, where ``meanwhile`` ran once the link had read it."""
    load = DefaultConversationStore.load

    async def loads(self: Any, thread_id: str, *, request: Any) -> Any:
        found = await load(self, thread_id, request=request)
        monkeypatch.setattr(DefaultConversationStore, "load", load)
        await meanwhile()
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
