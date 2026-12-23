from __future__ import annotations

from ag_ui.core import AssistantMessage, Message
from pydantic_ai.messages import ModelResponse, TextPart

from django_ag_ui.agent.message_citations.message_citations import message_citations
from django_ag_ui.agent.message_citations.stamp_citations import stamp_citations


def with_dumped_citations(response: ModelResponse, dumped: list[Message]) -> list[Message]:
    """``dumped``, each assistant message stamped with the citations of the parts it joined."""
    texts = [part for part in response.parts if isinstance(part, TextPart)]
    if not any(part.citations for part in texts):
        return dumped
    out: list[Message] = []
    taken = 0
    for message in dumped:
        if not isinstance(message, AssistantMessage) or message.content is None:
            out.append(message)
            continue
        content, at, cited = message.content, None, []
        while taken < len(texts):
            text = texts[taken].content
            if at is None and content.startswith(text):
                start = 0
            elif at is not None and content.startswith(text, at):
                start = at
            else:
                break
            cited += message_citations(content, start, texts[taken].citations or [])
            at, taken = start + len(text), taken + 1
        if at != len(content):
            return dumped
        out.append(stamp_citations(message, cited))
    return out if all(not part.content for part in texts[taken:]) else dumped


__all__ = ["with_dumped_citations"]
