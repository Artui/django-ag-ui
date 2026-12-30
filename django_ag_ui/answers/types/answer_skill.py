from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.http import HttpRequest

from django_ag_ui.answers.types.answer_subject import AnswerSubject

LABEL_FIELD = "{label}"


@dataclass(frozen=True)
class AnswerSkill:
    """One answer an [`AnswersServer`][django_ag_ui.AnswersServer] serves at ``answers/<name>/``.

    ``prompt`` holds ``{label}``, replaced by the subject's canonical label. ``subject``
    is called as ``subject(request, subject_id)`` off the event loop and returns an
    [`AnswerSubject`][django_ag_ui.AnswerSubject], or ``None``, which answers 404: it is
    the consumer's permission check. A changed prompt, tool scope or instructions changes
    ``revision_for``, so every stored answer of the skill goes stale.

    A skill with ``shared_subject`` is shared: one stored answer per subject and version,
    read by every reader ``subject`` admits. ``shared_subject(subject_id)`` takes no
    request and returns what every such reader may be told: the label, version and
    context, and the canonical ``id``. ``subject`` stays the gate on every read, and
    nothing else of its result is used. ``can_regenerate(request)`` decides whether the
    reader may regenerate; without it a shared skill refuses regenerate with 403 and a
    per-principal skill allows it. On a mount with ``detach=True`` it also decides who may
    cancel a shared answer's run, by the same rule; a person may always cancel their own
    per-principal answer. See [Shared answers](answers.md#shared-answers).

    ``tools``, when given, names the only tools this skill's runs are offered: it narrows
    the mount's read-only set and never widens it. ``toolsets`` are this skill's own,
    offered to its runs alone and filtered as the mount's are. See
    [Tools per skill](answers.md#tools-per-skill).
    """

    name: str
    prompt: str
    subject: Callable[[HttpRequest, str], AnswerSubject | None]
    shared_subject: Callable[[str], AnswerSubject | None] | None = None
    can_regenerate: Callable[[HttpRequest], bool] | None = None
    tools: Iterable[str] | None = None
    toolsets: Sequence[Any] = ()

    def __post_init__(self) -> None:
        if isinstance(self.tools, str):
            raise ImproperlyConfigured(f"AnswerSkill {self.name!r} tools must list names")
        if self.tools is not None:
            object.__setattr__(self, "tools", frozenset(self.tools))
        object.__setattr__(self, "toolsets", tuple(self.toolsets))
        if not self.name or "/" in self.name:
            raise ImproperlyConfigured(f"AnswerSkill name {self.name!r} must be one URL segment")
        if LABEL_FIELD not in self.prompt:
            raise ImproperlyConfigured(f"AnswerSkill {self.name!r} prompt has no {LABEL_FIELD}")

    @property
    def shared(self) -> bool:
        """Whether every admitted reader reads one stored answer."""
        return self.shared_subject is not None

    def revision_for(self, *instructions: str) -> str:
        """A hash of the prompt, tool scope and the run's ``instructions``, in every answer key."""
        tools = None if self.tools is None else sorted(self.tools)
        scope = [tools, [_toolset_names(toolset) for toolset in self.toolsets]]
        shaped = json.dumps([self.prompt, scope, *instructions])
        return hashlib.sha256(shaped.encode()).hexdigest()[:16]

    def prompt_for(self, label: str) -> str:
        """The prompt with ``{label}`` replaced by ``label``."""
        return self.prompt.replace(LABEL_FIELD, label)


def _toolset_names(toolset: Any) -> str | list[str]:
    """A toolset's id, else its tool names, else its type: what tells two toolsets apart."""
    if getattr(toolset, "id", None) is not None:
        return toolset.id
    tools = getattr(toolset, "tools", None)
    if isinstance(tools, Mapping):
        return sorted(tools)
    return type(toolset).__qualname__


__all__ = ["AnswerSkill"]
