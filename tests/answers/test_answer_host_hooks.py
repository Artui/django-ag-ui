from __future__ import annotations

import gc
import json
import weakref
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest, JsonResponse
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.contrib.store.default_conversation_store import DefaultConversationStore
from django_spec_agents.contrib.store.default_run_store import DefaultRunStore
from django_spec_agents.contrib.store.models import StoredConversation
from django_spec_agents.registry.tool_registry import ToolRegistry
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.ui.ag_ui import AGUIAdapter

from django_ag_ui import AnswerSkill, AnswersServer
from tests.answers import test_shared_answers as shared
from tests.answers.test_answers_server import (
    _answered,
    _get,
    _Model,
    _post,
    _Refuse,
    _server,
    _Subjects,
)


class _Seen:
    """Records each request a hook was handed, and answers what the test sets."""

    def __init__(self, answer: Any = None) -> None:
        self.requests: list[HttpRequest] = []
        self.answer = answer

    def instructions(self, request: HttpRequest) -> str:
        self.requests.append(request)
        return self.answer

    def deps(self, request: HttpRequest) -> AgentDeps:
        self.requests.append(request)
        return AgentDeps(user=request.user, call_context={"request": request})


class _Gate:
    def __init__(self, refusal: Any = None) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.refusal = refusal

    def __call__(
        self, request: HttpRequest, skill: AnswerSkill, key: str, run_id: str
    ) -> JsonResponse | None:
        self.calls.append((request, skill, key, run_id))
        return self.refusal


@pytest.mark.django_db(transaction=True)
async def test_a_changed_static_instructions_makes_a_new_answer() -> None:
    model, runs = _Model(), DefaultRunStore()
    store = DefaultConversationStore()
    before = _server(model, run_store=runs, conversation_store=store, instructions="Be brief.")
    first = await _answered(before)

    after = _server(model, run_store=runs, conversation_store=store, instructions="Be long.")

    assert (await _get(after)).status_code == 404
    second = await _answered(after)
    assert second["thread_id"] != first["thread_id"]
    assert len(model.calls) == 2


@pytest.mark.django_db(transaction=True)
async def test_changed_per_request_instructions_make_a_new_answer_and_reach_the_run() -> None:
    model, seen = _Model(), _Seen("Today is Monday.")
    server = _server(model, instructions_for_request=seen.instructions)
    first = await _answered(server)
    assert "Today is Monday." in model.seen()

    seen.answer = "Today is Tuesday."

    assert (await _get(server)).status_code == 404
    second = await _answered(server)
    assert second["thread_id"] != first["thread_id"]
    assert "Today is Tuesday." in model.seen()
    assert all(r.user.pk == 1 for r in seen.requests)


@pytest.mark.django_db(transaction=True)
async def test_a_chat_deps_factory_reads_the_built_run_input_from_the_body() -> None:
    model, seen = _Model(), _Seen()
    server = _server(model, deps_factory=seen.deps)

    settled = await _answered(server)

    (request,) = seen.requests
    assert b'"threadId"' in request.body
    run_input = AGUIAdapter.build_run_input(request.body)
    assert run_input.thread_id == settled["thread_id"]
    assert run_input.run_id == settled["run_id"]
    assert request.user.pk == 1


@pytest.mark.django_db(transaction=True)
async def test_a_shared_skill_hands_both_hooks_the_tool_facing_request() -> None:
    model, instructions, deps = _Model(), _Seen("Shared rules."), _Seen()
    server = shared._server(
        model, instructions_for_request=instructions.instructions, deps_factory=deps.deps
    )

    first = await shared._answered(server, user=1)
    second = await shared._settled(server, user=2)

    assert first["thread_id"] == second["thread_id"]
    assert len(model.calls) == 1
    assert "Shared rules." in model.seen()
    for request in [*instructions.requests, *deps.requests]:
        assert isinstance(request.user, AnonymousUser)
        assert not request.COOKIES
        assert "HTTP_AUTHORIZATION" not in request.META
        assert getattr(request, "session", None) is None
    (built,) = deps.requests
    assert AGUIAdapter.build_run_input(built.body).thread_id == first["thread_id"]


class _Lifetime:
    """Logs the model call and the finalizer a deps_factory ties to the request it receives."""

    def __init__(self) -> None:
        self.log: list[str] = []

    def deps(self, request: HttpRequest) -> AgentDeps:
        weakref.finalize(request, self.log.append, "finalized")
        return AgentDeps(user=request.user)

    def model(self) -> FunctionModel:
        async def stream_fn(messages: list[Any], info: AgentInfo) -> Any:
            self.log.append("model")
            yield "answer"

        return FunctionModel(stream_function=stream_fn)


@pytest.mark.parametrize("kind", ["per-principal", "shared"])
@pytest.mark.django_db(transaction=True)
async def test_the_deps_factory_request_lives_until_the_model_has_run(kind: str) -> None:
    lifetime = _Lifetime()
    gc.disable()
    try:
        if kind == "shared":
            await shared._answered(shared._server(lifetime.model(), deps_factory=lifetime.deps))
        else:
            await _answered(_server(lifetime, deps_factory=lifetime.deps))
    finally:
        gc.enable()

    assert lifetime.log == ["model", "finalized"]


@pytest.mark.django_db(transaction=True)
async def test_the_before_run_hook_sees_the_skill_key_and_run_id() -> None:
    model, gate = _Model(), _Gate()
    server = _server(model, before_run=gate)

    settled = await _answered(server)
    await _post(server)

    ((request, skill, key, run_id),) = gate.calls
    assert request.user.pk == 1
    assert skill.name == "explain"
    assert key == settled["thread_id"]
    assert run_id == settled["run_id"]


@pytest.mark.django_db(transaction=True)
async def test_the_before_run_hook_refuses_with_its_response() -> None:
    model = _Model()
    server = _server(model, before_run=_Gate(JsonResponse({"error": "quota"}, status=402)))

    response = await _post(server)

    assert response.status_code == 402
    assert model.calls == []
    assert (await _get(server)).status_code == 404


@pytest.mark.django_db(transaction=True)
async def test_a_refused_regenerate_keeps_the_stored_answer() -> None:
    model, gate = _Model(), _Gate()
    server = _server(model, before_run=gate)
    first = await _answered(server)

    gate.refusal = JsonResponse({"error": "quota"}, status=402)
    response = await _post(server, regenerate=True)

    assert response.status_code == 402
    kept = await _get(server)
    assert kept.status_code == 200
    assert json.loads(kept.content)["text"] == first["text"] == "answer 1"


@pytest.mark.django_db(transaction=True)
async def test_on_a_shared_skill_the_before_run_hook_sees_the_reader() -> None:
    gate = _Gate()
    server = shared._server(_Model(), before_run=gate)

    settled = await shared._answered(server, user=2)

    ((request, _, key, _),) = gate.calls
    assert request.user.pk == 2
    assert key == settled["thread_id"]


@pytest.mark.django_db(transaction=True)
async def test_the_throttle_runs_before_the_subject_and_the_before_run_hook() -> None:
    gate, subjects = _Gate(), _Subjects()
    resolved: list[str] = []

    def subject(request: HttpRequest, subject_id: str) -> Any:
        resolved.append(subject_id)
        return subjects(request, subject_id)

    server = AnswersServer(
        ToolRegistry(),
        skills=[AnswerSkill("explain", "Explain {label}.", subject)],
        model=_Model().model(),
        csrf_exempt=True,
        run_store=DefaultRunStore(),
        conversation_store=DefaultConversationStore(),
        throttle=_Refuse(),
        before_run=gate,
    )

    response = await _post(server)

    assert response.status_code == 429
    assert resolved == []
    assert gate.calls == []


class _AsyncGate:
    async def __call__(self, request: HttpRequest, skill: AnswerSkill, key: str, run: str) -> None:
        return None


async def _async_gate(request: HttpRequest, skill: AnswerSkill, key: str, run: str) -> None:
    return None


@pytest.mark.parametrize("gate", [_async_gate, _AsyncGate()])
def test_an_async_before_run_hook_is_refused(gate: Any) -> None:
    with pytest.raises(ImproperlyConfigured, match="before_run must be synchronous"):
        _server(_Model(), before_run=gate)


@pytest.mark.django_db(transaction=True)
async def test_both_request_hooks_run_off_the_event_loop() -> None:
    def instructions(request: HttpRequest) -> str:
        return f"Stored: {StoredConversation.objects.filter(thread_id='none').exists()}."

    def gate(request: HttpRequest, skill: AnswerSkill, key: str, run_id: str) -> None:
        StoredConversation.objects.exists()

    model = _Model()
    server = _server(model, instructions_for_request=instructions, before_run=gate)

    settled = await _answered(server)

    assert settled["text"] == "answer 1"
    assert "Stored: False." in model.seen()


def test_the_revision_takes_every_instruction() -> None:
    skill = AnswerSkill("explain", "Explain {label}.", _Subjects())

    assert skill.revision_for("a") != skill.revision_for("b")
    assert skill.revision_for("a") != skill.revision_for("a", "b")
    assert skill.revision_for("a", "b") != skill.revision_for("ab")


@pytest.mark.django_db(transaction=True)
async def test_with_a_hook_a_changed_static_instructions_still_makes_a_new_answer() -> None:
    model, runs = _Model(), DefaultRunStore()
    store = DefaultConversationStore()
    hooked = {"run_store": runs, "conversation_store": store}
    hooked["instructions_for_request"] = lambda request: "Same."
    before = _server(model, instructions="Be brief.", **hooked)
    first = await _answered(before)

    after = _server(model, instructions="Be long.", **hooked)

    assert (await _get(after)).status_code == 404
    assert (await _answered(after))["thread_id"] != first["thread_id"]
