from __future__ import annotations

from pydantic_ai.exceptions import ToolFailed


class HeadlessThrottledError(ToolFailed):
    """``headless_throttle`` refused a run that nobody posted; ``retry_after`` is in seconds.

    Nothing was started or claimed. It is a ``ToolFailed``, so a tool that starts a run, such as
    ``start_session``, tells the model this message and the calling run goes on.
    """

    def __init__(self, retry_after: int) -> None:
        super().__init__(
            f"The run was not started: too many were. Try again in {retry_after} seconds."
        )
        self.retry_after = retry_after


__all__ = ["HeadlessThrottledError"]
