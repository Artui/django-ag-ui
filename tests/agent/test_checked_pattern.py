from __future__ import annotations

from django.core.checks import Warning as CheckWarning
from django.http import HttpResponse
from django.urls import path

from django_ag_ui.agent.checked_pattern import CheckedPattern


def test_a_route_with_a_check_of_its_mount_keeps_the_checks_django_runs_on_a_route() -> None:
    of_the_mount = CheckWarning("the mount's own", id="mount.W001")
    route = path("runs/", lambda request: HttpResponse(), name="a:colon")

    checked = CheckedPattern(route, lambda: [of_the_mount])

    assert [message.id for message in checked.check()] == ["urls.W003", "mount.W001"]
