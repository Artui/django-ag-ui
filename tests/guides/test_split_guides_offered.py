from __future__ import annotations

from typing import Any

from ag_ui.core import ActivityMessage, UserMessage

from django_ag_ui import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.persistence.split_guides_offered import split_guides_offered


def _record(content: Any, activity_type: str = GUIDES_OFFERED_EVENT_NAME) -> ActivityMessage:
    return ActivityMessage(id="g", role="activity", activity_type=activity_type, content=content)


def test_records_are_removed_and_their_names_gathered_once_in_first_seen_order() -> None:
    user = UserMessage(id="u1", role="user", content="hi")
    other = _record({"names": ["x"]}, activity_type="mcp-apps")
    messages = [_record({"names": ["b", "a"]}), user, other, _record({"names": ["a", "c"]})]
    assert split_guides_offered(messages) == ([user, other], ["b", "a", "c"])


def test_a_malformed_record_is_removed_and_gives_no_names() -> None:
    malformed = [_record({"names": "b"}), _record({"other": 1}), _record({"names": [3, None]})]
    assert split_guides_offered(malformed) == ([], [])
