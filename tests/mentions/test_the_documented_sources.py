from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from asgiref.sync import sync_to_async
from django.contrib.auth.models import Group, User
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.persistence.types.conversation import Conversation

from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.mentions import MentionRef, MentionSource
from django_ag_ui.mentions.checked_mentions import checked_mentions
from tests.authed_request_factory import AuthedAsyncRequestFactory

pytestmark = pytest.mark.django_db(transaction=True)

_PAGE = (Path(__file__).parents[2] / "docs/mentions.md").read_text()


def _documented() -> dict[str, Any]:
    """What the page's ``myproject/mentions.py`` blocks define."""
    defined: dict[str, Any] = {}
    for block in re.findall(r'```python title="myproject/mentions.py"\n(.*?)```', _PAGE, re.S):
        exec(block, defined)
    return defined


def _request(user: Any) -> Any:
    request = AuthedAsyncRequestFactory().get("/")
    request.user = user
    return request


def _ref(kind: str, id: str) -> MentionRef:
    return MentionRef(id=id, kind=kind, label="x", text="@x")


def test_the_people_source_offers_and_resolves_only_who_the_caller_may_see() -> None:
    people: MentionSource = _documented()["people"]
    team = Group.objects.create(name="sales")
    ana, bob, eve = (User.objects.create_user(n, f"{n}@example.com") for n in ("ana", "bob", "eve"))
    for member in (ana, bob):
        member.groups.add(team)
    refs = [_ref("person", id) for id in (str(bob.pk), str(eve.pk), "not-a-number", "9" * 30)]

    assert [m.label for m in people.search(_request(ana), "")] == ["ana", "bob"]
    assert people.resolve(_request(ana), refs) == {("person", str(bob.pk)): "bob, bob@example.com"}


async def test_the_conversations_source_resolves_to_the_title_of_the_callers_own() -> None:
    conversations: MentionSource = _documented()["conversations"]
    ana, bob = [await sync_to_async(User.objects.create_user)(name) for name in ("ana", "bob")]
    asked = [{"id": "m1", "role": "user", "content": "Quarterly numbers"}]
    for owner in (ana, bob):
        await DefaultConversationStore().save(
            Conversation(thread_id=f"t-{owner.username}", messages=asked), request=_request(owner)
        )

    (match,) = await conversations.search(_request(ana), "QUARTER")
    resolved = await conversations.resolve(_request(ana), [_ref("conversation", "t-bob")])

    assert (match.id, match.label) == ("t-ana", "Quarterly numbers")
    assert resolved == {("conversation", "t-ana"): "Quarterly numbers"}


def test_the_documented_sources_may_be_mounted_together() -> None:
    defined = _documented()
    sources = [defined["people"], defined["conversations"]]

    assert checked_mentions(sources, run_context=build_ag_ui_config().run_context) == tuple(sources)
