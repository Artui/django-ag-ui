from __future__ import annotations


class WidgetRequestError(Exception):
    """A widgets request refused: its `status`, the request key at fault and a `reason`, if any."""

    def __init__(
        self,
        status: int,
        message: str,
        *,
        field: str | None = None,
        reason: str | None = None,
        retry_after: int | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.field = field
        self.reason = reason
        self.retry_after = retry_after


__all__ = ["WidgetRequestError"]
