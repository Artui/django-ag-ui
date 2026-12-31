from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

ROUND_LIMIT_REASON = "round-limit"


@dataclass(frozen=True)
class RunStop:
    """Why the page started no further run, though the last one left it calls to answer."""

    reason: str
    limit: int | None = None
    """How many rounds of page tools the page lets one message take, if it said."""

    @classmethod
    def of(cls, content: Any) -> RunStop | None:
        """The stop ``content`` holds, or ``None`` where it is not one a page can state."""
        if not isinstance(content, Mapping) or content.get("reason") != ROUND_LIMIT_REASON:
            return None
        limit = content.get("limit")
        if limit is not None and (type(limit) is not int or limit < 1):
            return None
        return cls(ROUND_LIMIT_REASON, limit)

    def content(self) -> dict[str, Any]:
        told = {} if self.limit is None else {"limit": self.limit}
        return {"reason": self.reason, **told}


__all__ = ["RunStop"]
