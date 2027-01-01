from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest
from django_spec_agents.utils import is_unawaited

from django_ag_ui.named_agents.utils import MAX_TEXT_LENGTHS, admits
from django_ag_ui.widgets.utils import person_name

_NOBODY_ANSWERS = "No one may answer for it now."
# A reason saved before django-spec-agents 0.83.0 says "sponsor".
_NAMING_THE_STEWARD = tuple(f" is its {word}. {_NOBODY_ANSWERS}" for word in ("steward", "sponsor"))
_STOPPED = ("Its own work was stopped", "Its own work failed too often in a row")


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
        "pausedReason": _paused_reason(agent, in_full=can_write) if state == "paused" else "",
        "ownTools": list(agent.charter_tools),
        "canMention": can_mention,
        "canWrite": can_write,
        "canSetLimits": can_write and admits(policy, "can_set_limits", request, agent),
    }
    shown = _text(agent.shown_name())
    if shown != (texts["name"] or agent.handle):
        row["shownName"] = shown
    if steward := _steward(policy, request, agent):
        row["steward"] = steward
    if can_write:
        row["limits"] = {
            "runUsd": _amount(agent.charter_run_usd),
            "dayUsd": _amount(agent.charter_day_usd),
        }
    return row | _extras(policy, request, agent)


def _text(value: Any) -> str:
    """A nullable column holds ``None``, and a host may translate what it answers lazily."""
    return "" if value is None else str(value)


def _state(agent: Any) -> str:
    if agent.enabled:
        return "on"
    return "paused" if _text(agent.paused_reason).strip() else "off"


def _paused_reason(agent: Any, *, in_full: bool) -> str:
    """What django-spec-agents wrote may name the steward as ``str()`` does, or quote a limit."""
    reason = _text(agent.paused_reason)
    if reason.endswith(_NAMING_THE_STEWARD):
        return _NOBODY_ANSWERS
    if in_full:
        return reason
    return next((f"{said}." for said in _STOPPED if reason.startswith(f"{said}:")), reason)


def _steward(policy: Any, request: HttpRequest, agent: Any) -> str:
    """Never the user name where the policy's hook says nothing: it may be an email address."""
    hook = getattr(policy, "steward_name", None)
    if agent.steward is None:
        return ""
    if hook is None:
        return person_name(agent.steward)
    answer = hook(request, agent)
    return "" if is_unawaited(policy, "steward_name", answer) else _text(answer).strip()


def _extras(policy: Any, request: HttpRequest, agent: Any) -> dict[str, Any]:
    """The host's own keys; the contract never names one of its own with an underscore."""
    hook = getattr(policy, "row_extras", None)
    if hook is None:
        return {}
    answer = hook(request, agent)
    if is_unawaited(policy, "row_extras", answer):
        return {}
    extras = dict(answer or {})
    if plain := [key for key in extras if "_" not in str(key)]:
        raise ImproperlyConfigured(
            f"{type(policy).__name__}.row_extras() answered {plain}: put an underscore in each "
            "key, such as 'acme_team', so that it is never one of the contract's"
        )
    return extras


def _amount(value: Any) -> str | None:
    """As the column holds it; a host may start a new agent with a number or a text."""
    return None if value is None else f"{Decimal(str(value)):.4f}"


__all__ = ["named_agent_row"]
