from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.http import HttpRequest

from django_ag_ui.agent.named_agents.utils import MAX_TEXT_LENGTHS, admits, is_unawaited
from django_ag_ui.widgets.utils import person_name


def named_agent_row(
    policy: Any, request: HttpRequest, agent: Any, *, can_mention: bool, editable: bool
) -> dict[str, Any]:
    """One agent as the contract has it; its limits are for those who may write it."""
    can_write = editable and admits(policy, "can_write", request, agent)
    texts = {key: _text(getattr(agent, key)) for key in MAX_TEXT_LENGTHS}
    state = _state(agent)
    row = {
        "id": str(agent.pk),
        "handle": agent.handle,
        **texts,
        "state": state,
        "pausedReason": agent.paused_reason if state == "paused" else "",
        "ownTools": list(agent.charter_tools),
        "canMention": can_mention,
        "canWrite": can_write,
        "canSetLimits": can_write and admits(policy, "can_set_limits", request, agent),
    }
    shown = _text(agent.shown_name())
    if shown != (texts["name"] or agent.handle):
        row["shownName"] = shown
    if sponsor := _sponsor(policy, request, agent):
        row["sponsor"] = sponsor
    if can_write:
        row["limits"] = {
            "runUsd": _amount(agent.charter_run_usd),
            "dayUsd": _amount(agent.charter_day_usd),
        }
    return row


def _text(value: Any) -> str:
    """A nullable column holds ``None``, and a host may translate what it answers lazily."""
    return "" if value is None else str(value)


def _state(agent: Any) -> str:
    if agent.enabled:
        return "on"
    return "paused" if _text(agent.paused_reason).strip() else "off"


def _sponsor(policy: Any, request: HttpRequest, agent: Any) -> str:
    """Never the user name where the policy's hook says nothing: it may be an email address."""
    hook = getattr(policy, "sponsor_name", None)
    if agent.sponsor is None:
        return ""
    if hook is None:
        return person_name(agent.sponsor)
    answer = hook(request, agent)
    return "" if is_unawaited(policy, "sponsor_name", answer) else _text(answer).strip()


def _amount(value: Any) -> str | None:
    """As the column holds it; a host may start a new agent with a number or a text."""
    return None if value is None else f"{Decimal(str(value)):.4f}"


__all__ = ["named_agent_row"]
