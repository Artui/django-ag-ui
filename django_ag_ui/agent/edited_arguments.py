from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from ag_ui.core import ResumeEntry


def edited_arguments(resume: Iterable[ResumeEntry]) -> dict[str, dict[str, Any]]:
    """The arguments each approval in ``resume`` replaced, by the call it approves."""
    payloads = {e.interrupt_id.removeprefix("int-"): e.payload for e in resume}
    return {
        call: payload["editedArgs"]
        for call, payload in payloads.items()
        if isinstance(payload, dict) and isinstance(payload.get("editedArgs"), dict)
    }


__all__ = ["edited_arguments"]
