from __future__ import annotations

from ag_ui.core import ToolMessage
from django_spec_agents.persistence.types.conversation import Conversation
from pydantic import ValidationError

from django_ag_ui.agent.read_row import read_row
from django_ag_ui.constants import SAVED_RUN_ACTIVITY_TYPE
from django_ag_ui.persistence.last_results import last_results
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.utils import messages_from_jsonable


def stopped_results(stored: Conversation | None, run_id: str) -> list[ToolMessage]:
    # The results it ends on, if a page stopped after the run. Its records alone are read first.
    raw = [] if stored is None else [m for m in stored.messages if isinstance(m, dict)]
    records = [m for m in raw if m.get("activityType") == SAVED_RUN_ACTIVITY_TYPE]
    try:
        _, mark = split_saved_run(messages_from_jsonable(records))
        if stored is None or mark is None or mark.run_id != run_id or mark.stopped is None:
            return []
        row, mark = split_saved_run(read_row(stored))
    except ValidationError:
        return []
    return last_results(row) if mark is not None and mark.is_last else []


__all__ = ["stopped_results"]
