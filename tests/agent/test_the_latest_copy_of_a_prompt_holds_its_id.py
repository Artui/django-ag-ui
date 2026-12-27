from __future__ import annotations

from ag_ui.core import UserMessage
from pydantic_ai.messages import UserPromptPart

from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.sent_prompt import SentPrompt
from django_ag_ui.agent.under_sent_ids import under_sent_ids


def test_an_earlier_copy_of_a_recorded_prompt_gets_an_id_of_its_own() -> None:
    sent = SentPrompt(ClientPrompt.of(UserPromptPart("one"), "u1"))
    copies = [
        UserMessage(id=name, content="one", metadata={SentPrompt.KEY: sent})
        for name in ("first", "last")
    ]

    earlier, latest = under_sent_ids(copies)

    assert latest.id == "u1"
    assert earlier.id not in ("u1", "first")
