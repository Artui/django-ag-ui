from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Delivery:
    """The ``enqueue`` call a dumped message came from: a type no posted metadata can hold."""

    KEY = "django_ag_ui_enqueued"

    enqueue_id: str


__all__ = ["Delivery"]
