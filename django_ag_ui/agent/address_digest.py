from __future__ import annotations

from hashlib import sha256


def address_digest(address: str) -> str:
    """What names a linked file: a ``data:`` address is as long as the file it holds."""
    return sha256(address.encode()).hexdigest()


__all__ = ["address_digest"]
