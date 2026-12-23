from __future__ import annotations


class WorkItemThreadError(RuntimeError):
    """A run was started, without its lineage, on a thread that belongs to a work item.

    The run would act as the person alone, not as the agent the work is for. ``thread_id``
    names the thread, and nothing was claimed or saved.
    """

    def __init__(self, thread_id: str) -> None:
        super().__init__(
            f"thread {thread_id!r} belongs to a work item, and has no stored lineage to run with"
        )
        self.thread_id = thread_id


__all__ = ["WorkItemThreadError"]
