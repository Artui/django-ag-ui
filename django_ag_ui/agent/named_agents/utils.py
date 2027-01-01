from __future__ import annotations

import json
import logging
import re
from decimal import Decimal
from inspect import isawaitable
from typing import Any

from django.core.exceptions import ValidationError
from django.http import HttpRequest, JsonResponse
from django_spec_agents.named_agents import MAX_INSTRUCTIONS_LENGTH, AgentLimits, NamedAgentDraft
from django_spec_agents.utils import sync_answer

from django_ag_ui.widgets.utils import storable

MAX_TEXT_LENGTHS = {
    "name": 120,
    "description": 300,
    "instructions": MAX_INSTRUCTIONS_LENGTH,
}
_CEILINGS = {"runUsd": "charter_run_usd", "dayUsd": "charter_day_usd"}
_WIRE_KEY = {field: key for key, field in _CEILINGS.items()} | {"charter_tools": "ownTools"}
_REQUEST_KEYS = {*MAX_TEXT_LENGTHS, *_WIRE_KEY.values(), "enabled", "answerForIt", "limits"}
_AMOUNT = re.compile(r"[0-9]{1,8}([.][0-9]{1,4})?")
_NOT_AN_OBJECT = "The request body must be a JSON object."

_logger = logging.getLogger("django_ag_ui.named_agents")


def is_unawaited(owner: object, hook: str, answer: Any) -> bool:
    """Whether the sync ``hook`` gave an awaitable, so no answer: it is then closed and logged."""
    if not isawaitable(answer):
        return False
    sync_answer(answer)
    _logger.error(
        "%s.%s is async, and this hook is sync, so its answer was not used: write it with def.",
        type(owner).__qualname__,
        hook,
    )
    return True


def admits(policy: Any, hook: str, request: HttpRequest, agent: Any) -> bool:
    """What the policy's yes or no method says of ``agent``; one it does not have says no."""
    ask = getattr(policy, hook, None)
    return callable(ask) and bool(sync_answer(ask(request, agent)))


def refusal(error: ValidationError) -> JsonResponse:
    """A broken rule as the contract words it: a ``409`` where nobody answers for the agent."""
    by_field = getattr(error, "error_dict", None)
    if by_field is None:
        return JsonResponse({"error": error.messages[0]}, status=400)
    field, broken = next(iter(by_field.items()))
    first, key = broken[0], _WIRE_KEY.get(field, field)
    if first.code == "needs_sponsor":
        said = "Nobody answers for this agent, so it cannot be on."
        return JsonResponse({"error": said, "code": first.code}, status=409)
    body: dict[str, Any] = {"error": first.messages[0]}
    if key in _REQUEST_KEYS:
        body["field"] = key
    limit = (first.params or {}).get("limit_value")
    if first.code == "max_length" and key in MAX_TEXT_LENGTHS and limit is not None:
        body["code"] = f"{key}_too_long"
        body["params"] = {"limit": limit}
    elif first.code:
        body["code"] = first.code
    return JsonResponse(body, status=400)


def read_body(request: HttpRequest) -> dict[str, Any]:
    try:
        body = json.loads(request.body)
    except (ValueError, RecursionError) as error:
        raise ValidationError(_NOT_AN_OBJECT) from error
    if not isinstance(body, dict):
        raise ValidationError(_NOT_AN_OBJECT)
    return body


def read_draft(body: dict[str, Any]) -> NamedAgentDraft:
    """The three texts, no longer than the contract has them; a model's own rule comes later."""
    texts: dict[str, str] = {}
    for key, limit in MAX_TEXT_LENGTHS.items():
        text = body.get(key)
        if not isinstance(text, str):
            raise ValidationError({key: f"An agent needs {key!r} as a string."})
        if len(text) > limit:
            said = f"An agent's {key} has at most {limit} characters."
            long = ValidationError(said, code="max_length", params={"limit_value": limit})
            raise ValidationError({key: long})
        if not storable(text):
            raise ValidationError({key: f"{key!r} holds a character that cannot be stored."})
        texts[key] = text
    return NamedAgentDraft(**texts)


def read_switch(body: dict[str, Any]) -> tuple[bool, bool]:
    """``enabled``, and whether the caller offers to answer for the agent."""
    asked = {"enabled": body["enabled"], "answerForIt": body.get("answerForIt", False)}
    for key, value in asked.items():
        if not isinstance(value, bool):
            raise ValidationError({key: f"{key!r} must be true or false."})
    return asked["enabled"], asked["answerForIt"]


def read_limits(model: Any, limits: Any) -> AgentLimits:
    """Both amounts and the tools, all required; no amount where nothing counts what is spent."""
    if not isinstance(limits, dict):
        raise ValidationError({"limits": "'limits' must be an object."})
    amounts = {key: _read_amount(key, limits) for key in _CEILINGS}
    counts = model.spend_store() is not None
    for key, amount in amounts.items():
        if amount is not None and not counts:
            raise ValidationError({key: "What an agent spends is not counted here: send null."})
    tools = limits.get("ownTools")
    if not isinstance(tools, list) or not all(isinstance(name, str) for name in tools):
        raise ValidationError({"ownTools": "'ownTools' must be a list of tool names."})
    return AgentLimits(run_usd=amounts["runUsd"], day_usd=amounts["dayUsd"], tools=tools)


def _read_amount(key: str, limits: dict[str, Any]) -> Decimal | None:
    amount = limits.get(key, "")
    if amount is None:
        return None
    if not isinstance(amount, str) or not _AMOUNT.fullmatch(amount):
        raise ValidationError(
            {key: f"{key!r} must be null, or US dollars as a string, such as '0.50'."}
        )
    return Decimal(amount)


__all__ = [
    "MAX_TEXT_LENGTHS",
    "admits",
    "is_unawaited",
    "read_body",
    "read_draft",
    "read_limits",
    "read_switch",
    "refusal",
]
