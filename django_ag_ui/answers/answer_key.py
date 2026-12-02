from __future__ import annotations

import hashlib
import json

KEY_PREFIX = "ans-"
KEY_HEX_LENGTH = 40


def answer_key(owner_id: str, skill: str, revision: str, subject_id: str, version: str) -> str:
    """The answer's thread id: JSON keeps the fields apart, the owner keeps users apart."""
    fields = json.dumps([owner_id, skill, revision, subject_id, version])
    return KEY_PREFIX + hashlib.sha256(fields.encode()).hexdigest()[:KEY_HEX_LENGTH]


__all__ = ["answer_key"]
