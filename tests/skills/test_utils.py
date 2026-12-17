from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured

from django_ag_ui.skills.utils import ReservingPolicy, StoredSkillsForRun
from tests.forwarding_store import ForwardingStore
from tests.skillapp.models import ReservingTenantSkillPolicy, TenantSkillPolicy


def test_the_mount_reserves_its_registry_names_beside_the_policys_own() -> None:
    request = SimpleNamespace()
    assert ReservingPolicy(TenantSkillPolicy(), ["summarize"]).reserved_names(request) == {
        "summarize"
    }
    merged = ReservingPolicy(ReservingTenantSkillPolicy(), ["summarize"])
    assert merged.reserved_names(request) == {"summarize", "house-style"}


@pytest.mark.parametrize("context", [{}, {"request": SimpleNamespace(user=None)}])
async def test_a_run_whose_deps_carry_no_django_request_is_refused(context: dict) -> None:
    capability = StoredSkillsForRun(TenantSkillPolicy(), authoring=False)
    ctx = SimpleNamespace(deps=SimpleNamespace(call_context=context))
    with pytest.raises(ImproperlyConfigured, match="call_context"):
        await capability.for_run(ctx)  # ty: ignore[invalid-argument-type]


def test_a_policy_behind_a_forwarding_proxy_keeps_its_reserved_names() -> None:
    policy = ForwardingStore(ReservingTenantSkillPolicy())

    merged = ReservingPolicy(policy, ["summarize"])

    assert merged.reserved_names(SimpleNamespace()) == {"summarize", "house-style"}
