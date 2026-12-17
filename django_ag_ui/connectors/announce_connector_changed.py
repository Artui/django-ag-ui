from __future__ import annotations

from django.db import transaction
from django_spec_agents.connectors import AbstractConnector

from django_ag_ui.agent.publish_invalidation import INVALIDATION_SINK
from django_ag_ui.connectors.connectors_changed import connectors_changed


def announce_connector_changed(connector: AbstractConnector) -> None:
    """Queue ``ag_ui.connectors_changed`` for ``connector`` on the run streaming, once committed.

    A host's own tool calls it after it writes a connector during a run: a save does not
    announce itself. Call it from the thread that writes, inside the write's
    ``transaction.atomic()``, so the event is queued only if the write commits and is dropped
    if it rolls back. The event's ``{"id", "name"}`` is read at the call, so for a delete
    call it before ``delete()``, which clears the primary key::

        def remove_connector(connector: MyConnector) -> None:
            with transaction.atomic():
                announce_connector_changed(connector)
                connector.delete()

    Outside a run (an HTTP view, a management command, a worker) it does nothing.
    """
    sink = INVALIDATION_SINK.get()
    if sink is None:
        return
    event = connectors_changed(str(connector.pk), connector.name)
    transaction.on_commit(lambda: sink.append(event))


__all__ = ["announce_connector_changed"]
