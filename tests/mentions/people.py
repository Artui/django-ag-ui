from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from django.http import HttpRequest

from django_ag_ui.mentions import MentionMatch, MentionRef, MentionSource


class People:
    """A source of people whose ``resolve`` answers from ``known`` and records what it was asked."""

    def __init__(self, known: Mapping[str, Any] | None = None, *, kind: str = "person") -> None:
        self.known = {"42": "Ana Silva, head of sales"} if known is None else dict(known)
        self.kind = kind
        self.asked: list[list[MentionRef]] = []
        self.requests: list[HttpRequest] = []
        self.queries: list[str] = []

    def search(self, request: HttpRequest, query: str) -> list[MentionMatch]:
        self.requests.append(request)
        self.queries.append(query)
        return [MentionMatch(id=key, kind=self.kind, label=str(key)) for key in self.known]

    def resolve(self, request: HttpRequest, refs: Sequence[MentionRef]) -> dict[Any, Any]:
        self.requests.append(request)
        self.asked.append(list(refs))
        return {(self.kind, key): text for key, text in self.known.items()}

    def source(self, **fields: Any) -> MentionSource:
        defaults = {
            "name": "people",
            "trigger": "@",
            "label": "People",
            "kinds": (self.kind,),
            "search": self.search,
            "resolve": self.resolve,
        }
        return MentionSource(**(defaults | fields))


def reference(id: Any = "42", text: Any = "@Ana Silva", kind: Any = "person") -> dict[str, Any]:
    return {"id": id, "kind": kind, "label": "Ana Silva", "text": text}


def said(message_id: str, *references: Any) -> dict[str, Any]:
    """A user message carrying ``references`` as a browser posts them."""
    return {
        "id": message_id,
        "role": "user",
        "content": f"ask {message_id}",
        "metadata": {"mentions": list(references)},
    }


__all__ = ["People", "reference", "said"]
