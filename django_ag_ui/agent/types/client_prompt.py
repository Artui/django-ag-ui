from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from pydantic_ai.messages import BinaryContent, TextContent, UserPromptPart


@dataclass(frozen=True)
class ClientPrompt:
    """One prompt a client posted, as the request it was loaded into records it."""

    KEY = "django_ag_ui_client_prompts"

    id: str
    # The digest of its text, and of each inline file: a snapshot holds the prompt itself once.
    text: str
    files: list[str]
    metadata: Mapping[str, Any] | None = None
    # The run it was posted to: a request that joins two runs' prompts names only the later one.
    run_id: str | None = None

    @classmethod
    def of(
        cls, part: UserPromptPart, prompt_id: str = "", metadata: Mapping[str, Any] | None = None
    ) -> ClientPrompt:
        items = [part.content] if isinstance(part.content, str) else part.content
        texts = [one.content if isinstance(one, TextContent) else one for one in items]
        text = "".join(one for one in texts if isinstance(one, str))
        files = [sha256(one.data).hexdigest() for one in items if isinstance(one, BinaryContent)]
        return cls(prompt_id, sha256(text.encode()).hexdigest(), files, metadata)


__all__ = ["ClientPrompt"]
