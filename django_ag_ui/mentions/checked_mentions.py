from __future__ import annotations

from collections.abc import Hashable, Iterable, Sequence

from django.core.exceptions import ImproperlyConfigured

from django_ag_ui.config.types.run_context_config import RunContextConfig
from django_ag_ui.mentions.types.mention_source import MentionSource


def checked_mentions(
    sources: Sequence[MentionSource], *, run_context: RunContextConfig
) -> tuple[MentionSource, ...]:
    """``sources``, refused when one breaks the contract or two answer for the same thing."""
    if sources and run_context.max_chars < 1:
        raise ImproperlyConfigured(
            "AGUIServer(mentions=) needs RUN_CONTEXT['MAX_CHARS'] above 0: the agent would "
            "never be told what a person mentioned"
        )
    for source in sources:
        if not source.name:
            raise ImproperlyConfigured("AGUIServer(mentions=): every source needs a name")
        if not _is_trigger(source.trigger):
            raise ImproperlyConfigured(
                f"AGUIServer(mentions=): the source {source.name!r} has the trigger "
                f"{source.trigger!r}; a trigger is one character, and not a letter, a digit, "
                "whitespace or '/', which opens the skills menu"
            )
        if isinstance(source.kinds, str) or not source.kinds:
            raise ImproperlyConfigured(
                f"AGUIServer(mentions=): the source {source.name!r} needs kinds, a collection "
                f"naming at least one kind; got {source.kinds!r}"
            )
    _refuse_shared("trigger", (source.trigger for source in sources))
    _refuse_shared("name", (source.name for source in sources))
    _refuse_shared("kind", (kind for source in sources for kind in set(source.kinds)))
    return tuple(sources)


def _is_trigger(trigger: str) -> bool:
    """Each rule is a case of ``test_a_trigger_the_contract_forbids_is_refused``."""
    if len(trigger) != 1 or trigger in "/\ufeff":
        return False
    return not trigger.isalnum() and not trigger.isspace()


def _refuse_shared(what: str, values: Iterable[Hashable]) -> None:
    seen: set[Hashable] = set()
    for value in values:
        if value in seen:
            raise ImproperlyConfigured(
                f"AGUIServer(mentions=): two sources share the {what} {value!r}"
            )
        seen.add(value)


__all__ = ["checked_mentions"]
