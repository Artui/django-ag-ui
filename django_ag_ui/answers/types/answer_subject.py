from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnswerSubject:
    """What a skill's subject callable resolves a client's subject id to.

    ``label`` is the canonical name the prompt takes in place of ``{label}``; the raw
    client string never reaches the prompt. ``version`` is resolved on the server and is
    part of the answer's key, so a changed version is a new answer. ``context``, when
    given, reaches the model as fenced untrusted context, never as instructions.
    """

    label: str
    version: str
    context: str | None = None


__all__ = ["AnswerSubject"]
