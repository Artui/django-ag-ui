from __future__ import annotations

from typing import Any

from django_spec_agents.contrib.store.models import StoredConversation


async def delete_only_the_conversation(*_: Any) -> None:
    """Delete each thread as a host's own conversation store may, leaving what its runs stored."""
    await StoredConversation.objects.all().adelete()
