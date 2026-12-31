from __future__ import annotations

from ag_ui.core import ActivityMessage, AssistantMessage, UserMessage

from django_ag_ui.agent.with_stored_activities import with_stored_activities


def test_a_view_behind_an_answer_the_client_left_out_is_not_put_back() -> None:
    asked = UserMessage(id="u1", content="draw")
    left_out = AssistantMessage(id="a1", content="drawing")
    view = ActivityMessage(id="x1", activity_type="chart", content={})
    last = AssistantMessage(id="a2", content="drawn")
    posted = [asked, last, UserMessage(id="u2", content="again")]

    assert with_stored_activities(posted, [asked, left_out, view, last]) == posted
