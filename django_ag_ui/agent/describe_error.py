from __future__ import annotations

import traceback

from django_ag_ui.agent.type_names import type_names


def describe_error(error: BaseException) -> str:
    """`type_names` of a caught `error`, with the file and line it was raised at."""
    raised = traceback.extract_tb(error.__traceback__)[-1]
    return f"{type_names(error)} (raised at {raised.filename}:{raised.lineno})"


__all__ = ["describe_error"]
