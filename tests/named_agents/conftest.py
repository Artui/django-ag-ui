from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User

from tests.agentapp.desk import DeskPolicy
from tests.agentapp.models import DeskAgent


@pytest.fixture(autouse=True)
def _policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DeskAgent, "policy", DeskPolicy())
    monkeypatch.setattr(DeskAgent, "spending", object())


@pytest.fixture
def member(db: None) -> Any:
    return User.objects.create_user("mo")


@pytest.fixture
def editor(db: None) -> Any:
    return User.objects.create_user("eve", first_name="Eve", last_name="Ray", is_staff=True)


@pytest.fixture
def admin(db: None) -> Any:
    return User.objects.create_user("ada", is_staff=True, is_superuser=True)
