from __future__ import annotations

from base64 import b64decode
from hashlib import sha256
from typing import Any


def file_digest(part: Any) -> str | None:
    """The digest of the bytes ``part`` holds inline, or ``None`` when it holds none."""
    source = getattr(part, "source", None)
    if source is None or source.type != "data":
        return None
    return sha256(b64decode(source.value)).hexdigest()


__all__ = ["file_digest"]
