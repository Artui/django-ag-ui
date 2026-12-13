from __future__ import annotations

import datetime
from collections.abc import Iterable

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.http import HttpRequest
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.abstract_widget_pin import AbstractWidgetPin
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope


class Widget(AbstractWidget):
    """A widget with an owner, who alone writes it."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    @classmethod
    def widget_policy(cls) -> OwnerWidgetPolicy:
        return OwnerWidgetPolicy()


class WidgetPin(AbstractWidgetPin):
    widget = models.ForeignKey(Widget, on_delete=models.CASCADE)


class OwnerWidgetPolicy(WidgetPolicy[Widget]):
    """The ``press`` may share a snapshot and the ``guests`` write nothing."""

    def visible(self, request: HttpRequest) -> Iterable[Widget]:
        mine = Q(scope=WidgetScope.PERSONAL, owner=request.user)
        return Widget.objects.filter(mine | Q(scope=WidgetScope.SHARED)).order_by("pk")

    def can_write(self, request: HttpRequest, widget: Widget) -> bool:
        return widget.owner_id == request.user.pk and request.user.last_name != "guests"

    def new_widget(self, request: HttpRequest) -> Widget:
        return Widget(owner=request.user)

    def allows_shared_snapshot(self, request: HttpRequest, widget: Widget) -> bool:
        assert (widget.scope, widget.mode) == ("shared", "snapshot")
        return request.user.last_name == "press"

    def refresh_interval(self, request: HttpRequest, widget: Widget) -> datetime.timedelta:
        return datetime.timedelta(seconds=90.5)
