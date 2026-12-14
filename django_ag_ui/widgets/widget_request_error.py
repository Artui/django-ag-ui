from __future__ import annotations


class WidgetRequestError(Exception):
    """A widgets request refused, with its `status` and the request key at fault, if one is."""

    def __init__(
        self, status: int, message: str, *, field: str | None = None, retry_after: int | None = None
    ) -> None:
        super().__init__(message)
        self.status = status
        self.field = field
        self.retry_after = retry_after


__all__ = ["WidgetRequestError"]
