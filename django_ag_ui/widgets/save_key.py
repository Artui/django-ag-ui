from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from typing import Any

from django.core.cache import cache
from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget

from django_ag_ui.widgets.widget_request_error import WidgetRequestError

_HELD_SECONDS = 600
_KEPT_SECONDS = 24 * 60 * 60


class SaveKey:
    """One person's ``saveKey`` at one URL: held while it saves, then kept with its widget.

    Call it thread-sensitive alone: a ``release`` then waits for a write whose caller has gone."""

    def __init__(self, request: HttpRequest, body: dict[str, Any]) -> None:
        url = request.build_absolute_uri(request.path)
        name = _digest([url, str(request.user.pk), body["saveKey"]])
        self._held = f"django-ag-ui:widget:saving:{name}"
        self._kept = f"django-ag-ui:widget:saved:{name}"
        self._body = _digest({key: body[key] for key in body if key != "saveKey"})
        self._owner = uuid.uuid4().hex

    def take(self, find: Callable[[str], AbstractWidget]) -> AbstractWidget | None:
        """What the key made, read after the try as ``keep`` precedes ``release``, or ``None``."""
        taken = cache.add(self._held, self._owner, _HELD_SECONDS)
        made = self._made(find)
        if made is not None:
            self.release()
        elif not taken:
            raise WidgetRequestError(409, "this save is still running", reason="still_saving")
        else:
            cache.delete(self._kept)
        return made

    def keep(self, widget: AbstractWidget) -> None:
        """Name ``widget`` as what the key made, unless a later save has taken the key since."""
        if cache.get(self._held, self._owner) == self._owner:
            cache.add(self._kept, [self._body, str(widget.pk)], _KEPT_SECONDS)
        self.release()

    def release(self) -> None:
        """Let go of the key, if this save is the one that holds it."""
        if cache.get(self._held) == self._owner:
            cache.delete(self._held)

    def _made(self, find: Callable[[str], AbstractWidget]) -> AbstractWidget | None:
        """The kept widget, ``None`` where there is none or this caller cannot see it any more."""
        kept = cache.get(self._kept)
        if kept is None:
            return None
        body, widget_id = kept
        try:
            widget = find(widget_id)
        except WidgetRequestError:
            return None
        if body != self._body:
            message = "this key already saved a widget, from a different request"
            raise WidgetRequestError(409, message, reason="body_changed")
        return widget


def _digest(value: Any) -> str:
    """Hashed, since a cache may refuse a long key and need not hold what was sent."""
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


__all__ = ["SaveKey"]
