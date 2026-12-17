from __future__ import annotations

from typing import Any

from django.db import transaction

from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.skills.skills_changed import skills_changed


def announce_skill_changed(skill: Any) -> None:
    """Queue ``ag_ui.skills_changed`` for the stored ``skill`` on the run streaming, once committed.

    The authoring tools (``skill_authoring=True``) call it after each write. A host's own tool
    calls it after it saves a skill row during a run: a save does not announce itself. Call it
    from the thread that writes, inside the write's ``transaction.atomic()``, so the event is
    queued only if the write commits and is dropped if it rolls back::

        def rename_skill(skill: MySkill, name: str) -> None:
            with transaction.atomic():
                skill.name = name
                skill.save(update_fields=["name"])
                announce_skill_changed(skill)

    Outside a run (an HTTP view, a management command, a worker) it does nothing.
    """
    sink = INVALIDATION_SINK.get()
    if sink is None:
        return
    event = skills_changed(skill.name)
    transaction.on_commit(lambda: sink.append(event))


__all__ = ["announce_skill_changed"]
