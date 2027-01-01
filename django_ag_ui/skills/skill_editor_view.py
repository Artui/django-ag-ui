from __future__ import annotations

import json
from copy import copy
from typing import Any, get_args

from django.core.exceptions import PermissionDenied
from django.http import HttpRequest, HttpResponseNotAllowed, JsonResponse
from django.http.response import HttpResponseBase
from django_spec_agents.skills import (
    InvalidSkillError,
    SkillDraft,
    SkillLimitError,
    SkillPolicy,
    SkillScope,
    SkillWriteRefusedError,
    change_skill_scope,
    create_skill,
    disable_skill,
    enable_skill,
    update_skill,
)
from django_spec_agents.utils import (
    AuthorizePredicate,
    GetUser,
    auth_error_response,
    authorize,
    sync_answer,
)

from django_ag_ui.skills.managed_entry import managed_entry

_WRITES = frozenset({"POST", "PUT", "PATCH"})
_FLAGS = (("userInvocable", "user_invocable"), ("modelInvocable", "model_invocable"))
_WIRE_KEY = {field: key for key, field in _FLAGS}
_SCOPES: tuple[SkillScope, ...] = get_args(SkillScope)


class SkillEditorView:
    """The stored-skill editor: the one endpoint that sends a skill's body to the browser.

    Mounted by [`AGUIServer`][django_ag_ui.AGUIServer] with ``skill_editor=True``
    at ``skills/editor/`` and ``skills/editor/<id>/``, over a django-spec-agents
    ``SkillPolicy``. Every write goes through the runtime's own functions, so the
    name, size, count, reserved-name and ``can_write`` rules are the same ones the
    authoring tools apply:

    - ``GET    skills/editor/``      → ``{"skills": [...]}``, every skill the
      caller sees *and* ``can_write`` admits, disabled ones included. With
      ``?include=readonly`` also those it does not admit, each ``"editable": false``;
    - ``POST   skills/editor/``      → create from a whole skill (``201``);
    - ``PUT    skills/editor/<id>/`` → replace name, description, body and flags;
    - ``PATCH  skills/editor/<id>/`` → ``{"enabled": false}`` turns it off,
      ``{"enabled": true}`` back on, and ``{"scope": "shared"}`` or
      ``{"scope": "personal"}`` moves it there. The body holds exactly one of the two.

    A skill is ``{"id", "name", "description", "body", "userInvocable",
    "modelInvocable", "enabled"}``, plus ``scope`` (``"personal"`` or ``"shared"``)
    when the policy has a ``scope(request, skill)`` method that returns one. A write
    takes the same keys less ``id``, ``enabled`` and ``scope``; the two flags default
    to ``true``. A ``POST`` may add ``scope``, and a ``PUT`` ignores it. An ``<id>`` the
    caller cannot see or write is a ``404``, whichever it is. A broken rule is a
    ``400``, the skill cap a ``409`` and a refused write a ``403``, each
    ``{"error": "..."}`` with no body in it. A ``400`` adds ``"field"``, the write's key
    that broke the rule, when one did.

    When the policy also has ``place``, each skill carries ``scopes``, those this caller
    may move it to, and the list ``createScopes``, those a create may use with
    ``new_skill``'s own first. Neither asks about names, reserved names or the scanner:
    only the write does, so its refusal gives the reason.

    When the policy's ``managed`` names who manages a skill, its entry carries
    ``{"managed": {"by": "..."}}``. That is a label: ``can_write`` decides every write.

    The authentication seam and closed default are
    [`ThreadsView`][django_ag_ui.ThreadsView]'s. Like the threads endpoints it is
    CSRF-checked by default, unlike the threads endpoints: an unstated ``csrf_exempt``
    is ``False`` here, and only an explicit ``csrf_exempt=True`` exempts it. A write
    must also be ``application/json`` (else ``415``).
    """

    def __init__(
        self,
        policy: SkillPolicy[Any],
        *,
        require_authenticated: bool = True,
        get_user: GetUser | None = None,
        authorize: AuthorizePredicate | None = None,
        csrf_exempt: bool | None = None,
    ) -> None:
        self._policy = policy
        self._require_authenticated = require_authenticated
        self._get_user = get_user
        self._authorize_predicate = authorize
        self.csrf_exempt = csrf_exempt is True

    def __call__(self, request: HttpRequest, skill_id: str | None = None) -> HttpResponseBase:
        deny = authorize(
            request,
            get_user=self._get_user,
            require_authenticated=self._require_authenticated,
            authorize=self._authorize_predicate,
        )
        if deny is not None:
            return auth_error_response(deny)
        if request.method in _WRITES and request.content_type != "application/json":
            return JsonResponse({"error": "a write must be application/json"}, status=415)
        try:
            if skill_id is None:
                return self._collection(request)
            return self._item(request, skill_id)
        except SkillLimitError as error:
            return JsonResponse({"error": str(error)}, status=409)
        except InvalidSkillError as error:
            return JsonResponse(_invalid(error), status=400)
        except SkillWriteRefusedError as error:
            return JsonResponse({"error": str(error)}, status=403)

    def _collection(self, request: HttpRequest) -> HttpResponseBase:
        if request.method == "GET":
            skills = self._listed(request)
            if not self._places():
                return JsonResponse({"skills": skills})
            return JsonResponse({"skills": skills, **self._create_scopes(request)})
        if request.method == "POST":
            body = _body(request)
            asked = {"scope": body["scope"]} if "scope" in body else {}
            skill = create_skill(self._policy, request, _draft(body), **asked)
            return JsonResponse(self._labelled(request, skill), status=201)
        return HttpResponseNotAllowed(["GET", "POST"])

    def _item(self, request: HttpRequest, skill_id: str) -> HttpResponseBase:
        if request.method not in ("PUT", "PATCH"):
            return HttpResponseNotAllowed(["PUT", "PATCH"])
        skill = next((s for s in self._writable(request) if str(s.pk) == skill_id), None)
        if skill is None:
            return JsonResponse({"error": "not found"}, status=404)
        try:
            return JsonResponse(self._write(request, skill))
        except type(skill).DoesNotExist:
            return JsonResponse({"error": "not found"}, status=404)

    def _write(self, request: HttpRequest, skill: Any) -> dict[str, Any]:
        """Replace, move or switch ``skill``, and return its entry as written."""
        body = _body(request)
        if request.method == "PUT":
            return self._labelled(request, update_skill(self._policy, request, skill, _draft(body)))
        if ("scope" in body) == ("enabled" in body):
            raise InvalidSkillError("PATCH takes exactly one of 'scope' and 'enabled'.")
        if "scope" in body:
            return self._moved(
                request, change_skill_scope(self._policy, request, skill, body["scope"])
            )
        switch = enable_skill if _enabled(body) else disable_skill
        return self._labelled(request, switch(self._policy, request, skill))

    def _moved(self, request: HttpRequest, skill: Any) -> dict[str, Any]:
        """The entry after a move, which offers no other when the skill left the caller's reach."""
        if any(each.pk == skill.pk for each in self._writable(request)):
            return self._labelled(request, skill)
        return self._entry(request, skill, movable=False)

    def _listed(self, request: HttpRequest) -> list[dict[str, Any]]:
        """An older component offers Edit on all it gets, so the read-only ones are asked for."""
        asked = request.GET.get("include") == "readonly"
        entries = []
        for skill in self._policy.visible(request):
            if self._may_write(request, skill):
                entries.append(self._labelled(request, skill))
            elif asked:
                entry = self._labelled(request, skill, movable=False)
                entries.append(entry | {"editable": False})
        return entries

    def _writable(self, request: HttpRequest) -> list[Any]:
        """Every skill the caller sees that ``can_write`` admits: the only ones it may touch."""
        visible = self._policy.visible(request)
        return [skill for skill in visible if self._may_write(request, skill)]

    def _may_write(self, request: HttpRequest, skill: Any) -> bool:
        return bool(sync_answer(self._policy.can_write(request, skill)))

    def _labelled(
        self, request: HttpRequest, skill: Any, *, movable: bool = True
    ) -> dict[str, Any]:
        entry = self._entry(request, skill, movable=movable)
        return entry | managed_entry(self._policy, request, skill)

    def _entry(self, request: HttpRequest, skill: Any, *, movable: bool = True) -> dict[str, Any]:
        """The wire entry, with ``scope`` and ``scopes`` when the policy's optional methods say."""
        entry = _editor_entry(skill)
        scope = self._scope(request, skill)
        if scope is None:
            return entry
        entry["scope"] = scope
        if self._places():
            entry["scopes"] = [
                each
                for each in _SCOPES
                if movable and each != scope and self._may_move(request, skill, each)
            ]
        return entry

    def _scope(self, request: HttpRequest, skill: Any) -> Any:
        scope_of = getattr(self._policy, "scope", None)
        return None if scope_of is None else scope_of(request, skill)

    def _places(self) -> bool:
        return all(callable(getattr(self._policy, hook, None)) for hook in ("scope", "place"))

    def _may_move(self, request: HttpRequest, skill: Any, scope: SkillScope) -> bool:
        """Whether a move would pass ``place`` and, to share, ``can_write`` of the result."""
        placed = self._placed(request, skill, scope)
        if placed is None:
            return False
        return scope == "personal" or self._may_write(request, placed)

    def _placed(self, request: HttpRequest, skill: Any, scope: SkillScope) -> Any:
        """An unsaved copy of ``skill`` in ``scope``, or ``None`` when the policy refuses."""
        placed = copy(skill)
        policy: Any = self._policy
        try:
            policy.place(request, placed, scope)
        except (InvalidSkillError, PermissionDenied):
            return None
        return placed

    def _create_scopes(self, request: HttpRequest) -> dict[str, list[SkillScope]]:
        """``createScopes``, worked out on what ``new_skill`` makes, and absent if unlabelled."""
        try:
            skill = self._policy.new_skill(request)
        except (InvalidSkillError, PermissionDenied):
            return {"createScopes": []}
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            skill.created_by = user
        default = self._scope(request, skill)
        if default is None:
            return {}
        placed = {each: self._placed(request, skill, each) for each in _SCOPES}
        offered = [
            each
            for each, made in placed.items()
            if made is not None and self._may_write(request, made)
        ]
        return {"createScopes": sorted(offered, key=lambda each: each != default)}


def _editor_entry(skill: Any) -> dict[str, Any]:
    return {
        "id": str(skill.pk),
        "name": skill.name,
        "description": skill.description,
        "body": skill.body,
        "userInvocable": skill.user_invocable,
        "modelInvocable": skill.model_invocable,
        "enabled": skill.enabled,
    }


def _invalid(error: InvalidSkillError) -> dict[str, str]:
    if error.field is None:
        return {"error": str(error)}
    return {"error": str(error), "field": _WIRE_KEY.get(error.field, error.field)}


def _body(request: HttpRequest) -> dict[str, Any]:
    try:
        body = json.loads(request.body)
    except (ValueError, TypeError, RecursionError) as error:
        raise InvalidSkillError("The request body must be a JSON object.") from error
    if not isinstance(body, dict):
        raise InvalidSkillError("The request body must be a JSON object.")
    return body


def _draft(body: dict[str, Any]) -> SkillDraft:
    fields: dict[str, Any] = {}
    for key in ("name", "description", "body"):
        if not isinstance(body.get(key), str):
            raise InvalidSkillError(f"A skill needs {key!r} as a string.", field=key)
        fields[key] = body[key]
    for key, field in _FLAGS:
        value = body.get(key, True)
        if not isinstance(value, bool):
            raise InvalidSkillError(f"{key!r} must be true or false.", field=key)
        fields[field] = value
    return SkillDraft(**fields)


def _enabled(body: dict[str, Any]) -> bool:
    value = body["enabled"]
    if not isinstance(value, bool):
        raise InvalidSkillError(
            "PATCH takes {'enabled': true} or {'enabled': false}.", field="enabled"
        )
    return value


__all__ = ["SkillEditorView"]
