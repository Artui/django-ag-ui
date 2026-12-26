from __future__ import annotations

from django_spec_agents.contrib.store.models import StoredSnapshot

_KEYS = ("django_ag_ui_thread_prompts", "django_ag_ui_client_prompts")


async def saved_by_an_older_release() -> None:
    """Take from every stored step what a release before the prompt list did not write."""
    async for step in StoredSnapshot.objects.all():
        for message in step.messages:
            for key in _KEYS:
                (message.get("metadata") or {}).pop(key, None)
        await step.asave()


__all__ = ["saved_by_an_older_release"]
