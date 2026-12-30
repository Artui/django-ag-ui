from __future__ import annotations

import re

from django_ag_ui.constants import ANSWER_KEY_HEX_LENGTH, ANSWER_KEY_PREFIX

_KEY = re.compile(f"{ANSWER_KEY_PREFIX}[0-9a-f]{{{ANSWER_KEY_HEX_LENGTH}}}")


def is_answer_key(thread_id: str) -> bool:
    """Whether ``thread_id`` has the whole form of an answer's key, not only its prefix."""
    return _KEY.fullmatch(thread_id) is not None


__all__ = ["is_answer_key"]
