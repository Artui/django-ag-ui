from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User

from tests.agentapp.models import TeamAgent


def person(username: str, team: str = "ops") -> User:
    return User.objects.create_user(username, last_name=team)


def named_agent(handle: str, sponsor: User, **fields: Any) -> TeamAgent:
    """A named agent with a user row of its own as its identity."""
    User.objects.create_user(f"bot-{handle}")
    fields.setdefault("agent_id", "helper")
    return TeamAgent.objects.create(
        handle=handle, sponsor=sponsor, identity_key=f"bot-{handle}", **fields
    )


__all__ = ["named_agent", "person"]
