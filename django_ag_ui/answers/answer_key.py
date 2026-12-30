from __future__ import annotations

import hashlib
import json

from django_ag_ui.constants import ANSWER_KEY_HEX_LENGTH, ANSWER_KEY_PREFIX


def answer_key(owner_id: str, skill: str, revision: str, subject_id: str, version: str) -> str:
    """The answer's thread id: JSON keeps the fields apart, the owner keeps users apart."""
    fields = json.dumps([owner_id, skill, revision, subject_id, version])
    return ANSWER_KEY_PREFIX + hashlib.sha256(fields.encode()).hexdigest()[:ANSWER_KEY_HEX_LENGTH]


__all__ = ["answer_key"]
