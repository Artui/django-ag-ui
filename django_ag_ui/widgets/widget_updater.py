from __future__ import annotations

import copy
import json
import logging
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal, cast

from asgiref.sync import sync_to_async
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db import router, transaction
from django.http import HttpRequest
from django.utils.timezone import get_current_timezone
from django_spec_agents.types.self_gated_metadata_key import SELF_GATED_METADATA_KEY
from django_spec_agents.types.x_confirm_key import X_CONFIRM_KEY
from django_spec_agents.widgets.abstract_widget import AbstractWidget
from django_spec_agents.widgets.invalid_widget_error import InvalidWidgetError
from django_spec_agents.widgets.save_widget import save_widget
from django_spec_agents.widgets.types.widget_draft import WidgetDraft
from django_spec_agents.widgets.types.widget_mode import WidgetMode
from django_spec_agents.widgets.types.widget_policy import WidgetPolicy
from django_spec_agents.widgets.types.widget_scope import WidgetScope
from django_spec_agents.widgets.widget_data import widget_data
from django_spec_agents.widgets.widget_write_refused_error import WidgetWriteRefusedError
from pydantic import TypeAdapter
from pydantic_ai import RunContext, Tool
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.messages import ModelMessage, ToolCallPart, ToolReturnPart
from pydantic_ai.tools import ToolDefinition
from typing_extensions import TypedDict

from django_ag_ui.agent.publish_invalidation import publish_invalidation
from django_ag_ui.agent.resource_invalidation import WIDGETS_KEY
from django_ag_ui.agent.type_names import type_names
from django_ag_ui.widgets.find_drawn_surfaces import find_drawn_surfaces
from django_ag_ui.widgets.types.drawn_surface import DrawnSurface
from django_ag_ui.widgets.utils import (
    QUOTED_CHARS,
    READ_WIDGET_TOOL_NAME,
    UPDATE_WIDGET_TOOL_NAME,
    WIDGET_REFUSAL,
    may_save_own,
    may_write,
    newly_frozen,
    newly_unbound,
    no_longer_bound,
    quoted,
    readable_recipe,
    refuse_unless_1_0,
    shown_files,
    storable,
)
from django_ag_ui.widgets.widget_refresher import WidgetRefresher
from django_ag_ui.widgets.widget_request_error import WidgetRequestError
from django_ag_ui.widgets.widget_saver import WidgetSaver

_logger = logging.getLogger(__name__)
_MAY_NOT = "The person you are talking to may not change this widget."
_SAVE_OWN = (
    " They can save a new drawing of it as a widget of their own, so tell them that. Draw it with "
    "render_a2ui first if you have not."
)
_MOVED = (
    "The widget changed after you read it, so nothing was written. Call read_widget again, draw "
    "the widget again with render_a2ui, then call update_widget with the new version and scope."
)
_NOT_DRAWN = (
    "There is no drawing to update the widget with. Read the widget with read_widget, then draw "
    "it with render_a2ui, and call update_widget after that."
)
_BAD_TITLE = f"A title is 1 to {QUOTED_CHARS} characters of text. Call update_widget with another."
_MOST_EDITED = 1_000
_EDITED = (
    "The person changed the arguments when they approved, so the card did not show them. Nothing "
    "was written: call the tool again with {}, and the person approves a fresh card."
)
_DESCRIPTION = """\
Replace the saved widget this person is asking about with the widget you drew last.

Call this only when they ask to change the saved widget itself. In this order:

1. Read the widget with `read_widget`.
2. Call the data tools for the values it shows, even when only its looks change. A value that no
   tool call of this chat gave would stop refreshing, and what `read_widget` answers is no such
   call.
3. Keep each path that `read_widget` marks `bound` where it is in the data.
4. Draw the whole widget with `render_a2ui`.
5. Call this, in a later step than the drawing.

`widget_id`, `version` and `scope` are the `id`, `version` and `scope` that `read_widget` answered.
`scope` says what you read and does not change it. Leave `title` out to keep the title.

The person is asked first, on a card. The update is final: the widget as it was is not kept. When
the answer is a sentence, nothing was written, and it says why and what to do. The answer may list
`noLongerBound`, `newlyFrozen` and `newlyUnbound` (buttons that do nothing): tell the person."""


class _Arguments(TypedDict):
    widget_id: str
    version: int
    scope: Literal["personal", "shared"]
    title: str | None


_ARGUMENTS = TypeAdapter(_Arguments)


class _NotUpdated(Exception):
    """An update refused, in the whole sentence the agent is told."""


class WidgetUpdater:
    """Replaces a saved widget with the chat's latest drawing, once the person approves a card."""

    def __init__(
        self,
        policy: WidgetPolicy[Any],
        *,
        saver: WidgetSaver,
        refresher: WidgetRefresher,
        step_store: Callable[[HttpRequest], Any],
        find: Callable[[HttpRequest, str], AbstractWidget],
        files: Any = None,
    ) -> None:
        self._policy = policy
        self._saver = saver
        self._refresher = refresher
        self._step_store = step_store
        self._find = find
        self._keep = getattr(files, "keep_for_widget", None)

    def tool(
        self, request: HttpRequest, thread_id: str, named: str | None, resumed: Collection[str]
    ) -> Tool[Any]:
        """The tool for the widget the run names and those whose ``resumed`` call it answers."""

        async def update_widget(
            ctx: RunContext[Any],
            widget_id: str,
            version: int,
            scope: Literal["personal", "shared"],
            title: str | None = None,
        ) -> dict[str, Any] | str:
            arguments = _Arguments(widget_id=widget_id, version=version, scope=scope, title=title)
            if _edited(ctx, arguments):
                return _EDITED.format(json.dumps(arguments)[:_MOST_EDITED])
            if widget_id != named and widget_id not in resumed:
                return WIDGET_REFUSAL
            try:
                return await self._update(ctx, request, thread_id, arguments)
            except _NotUpdated as refused:
                return str(refused)
            except WidgetRequestError as error:
                wait = "" if error.retry_after is None else f" Wait {error.retry_after} seconds."
                return f"The widget was not changed: {error}.{wait}"
            except (InvalidWidgetError, WidgetWriteRefusedError) as error:
                return f"The widget was not changed: {error}"

        async def prepare(ctx: RunContext[Any], tool_def: ToolDefinition) -> ToolDefinition | None:
            # The call a resume answers has to find its tool, whatever became of the widget.
            if resumed or await self._offered(request, cast("str", named)):
                return tool_def
            return None

        return Tool(
            cast("Any", update_widget),
            name=UPDATE_WIDGET_TOOL_NAME,
            description=_DESCRIPTION,
            prepare=prepare,
            metadata={SELF_GATED_METADATA_KEY: True},
        )

    async def _offered(self, request: HttpRequest, widget_id: str) -> bool:
        def writable() -> bool:
            return may_write(self._policy, request, self._find(request, widget_id))

        try:
            return await sync_to_async(writable, thread_sensitive=True)()
        except (WidgetRequestError, PermissionDenied):
            return False
        except Exception as error:
            _logger.warning(
                "Whether person %s may change widget %r is unknown, so they may not: %s.",
                request.user.pk,
                widget_id,
                type_names(error),
            )
            return False

    async def _update(
        self, ctx: RunContext[Any], request: HttpRequest, thread_id: str, asked: _Arguments
    ) -> dict[str, Any]:
        """The same checks before the card and after it: either may be days after the read."""
        in_thread = sync_to_async(self._as_read, thread_sensitive=True)
        widget = await in_thread(request, asked)
        surface = await self._drawn(ctx, request, thread_id, asked["widget_id"])
        refuse_unless_1_0(surface.operations)
        if not ctx.tool_call_approved:
            card = sync_to_async(self._card, thread_sensitive=True)
            text = await card(request, widget, asked["title"])
            raise ApprovalRequired(metadata={X_CONFIRM_KEY: text})
        recipe = readable_recipe(widget)
        local = getattr(get_current_timezone(), "key", settings.TIME_ZONE)
        draft = await self._saver.draft(
            request,
            surface,
            widget.title if asked["title"] is None else asked["title"],
            WidgetScope(widget.scope),
            WidgetMode(widget.mode),
            timezone=local if recipe is None else recipe.timezone,
            replaced=widget,
        )
        written = await sync_to_async(self._write, thread_sensitive=True)(
            request, widget, asked, draft
        )
        await self._announce(request, written)
        answer = {"id": str(written.pk), "title": written.title, "version": written.version}
        return answer | {key: names for key, names in _changes(widget, draft).items() if names}

    async def _announce(self, request: HttpRequest, written: AbstractWidget) -> None:
        """Once committed; the floor goes first, or a page that refreshes at once has to wait."""
        try:
            await self._refresher.let_one_through(request, written)
        except Exception as error:
            _logger.error(
                "Widget %r was updated, but its refresh is still held back: %s.",
                str(written.pk),
                type_names(error),
            )
        key = f"{WIDGETS_KEY}/{written.pk}"
        publish_invalidation(WIDGETS_KEY, key, reason="widget_updated")

    def _as_read(self, request: HttpRequest, asked: _Arguments) -> AbstractWidget:
        """The widget, if this person may replace it and it is still the one the agent read."""
        try:
            widget = self._find(request, asked["widget_id"])
            writable = may_write(self._policy, request, widget)
        except WidgetRequestError:
            raise _NotUpdated(WIDGET_REFUSAL) from None
        except PermissionDenied:
            _logger.warning(
                "The widget policy refused person %s widget %r", request.user.pk, asked["widget_id"]
            )
            raise _NotUpdated(WIDGET_REFUSAL) from None
        if not writable:
            raise _NotUpdated(_MAY_NOT + self._own_offer(request, asked["widget_id"]))
        _refuse_moved(widget, asked)
        title = asked["title"]
        if title is not None and not (
            title.strip() and len(title) <= QUOTED_CHARS and storable(title)
        ):
            raise _NotUpdated(_BAD_TITLE)
        return widget

    def _own_offer(self, request: HttpRequest, widget_id: str) -> str:
        """The sentence on saving their own, unless they may not or the policy cannot say."""
        try:
            return _SAVE_OWN if may_save_own(self._policy, request) else ""
        except Exception as error:
            _logger.warning(
                "Whether a widget of their own can be saved beside %r is unknown: %s.",
                widget_id,
                type_names(error),
            )
            return ""

    async def _drawn(
        self, ctx: RunContext[Any], request: HttpRequest, thread_id: str, widget_id: str
    ) -> DrawnSurface:
        """The newest drawing between the last reading of the widget and this call."""
        calls = _returned_after_reading(ctx.messages, ctx.tool_call_id, widget_id)
        drawn = await find_drawn_surfaces(self._step_store(request), thread_id, calls)
        surface = next((drawn[call] for call in calls if call in drawn), None)
        if surface is None:
            raise _NotUpdated(_NOT_DRAWN)
        return surface

    def _card(self, request: HttpRequest, widget: AbstractWidget, title: str | None) -> str:
        """All the person consents to, with the texts other people wrote quoted."""
        renamed = "" if title is None else f" and call it {quoted(title.strip())}"
        text = (
            f"Replace the saved widget {quoted(widget.title)} with the latest drawing above"
            f"{renamed}? This is final: the widget as it is now is not kept."
        )
        if widget.scope != WidgetScope.SHARED:
            return text
        text += " It is shared, so everyone who sees it gets the new one."
        if self._changes_hands(request, widget):
            text += " If it is taken back as personal later, it will be yours."
        return text

    def _changes_hands(self, request: HttpRequest, widget: AbstractWidget) -> bool:
        """Whether the policy goes by ``saved_by``, which a save sets to this person."""
        personal = copy.copy(widget)
        personal.scope = WidgetScope.PERSONAL
        if may_write(self._policy, request, personal):
            return False
        personal.saved_by = cast("Any", request.user)
        return may_write(self._policy, request, personal)

    def _write(
        self, request: HttpRequest, widget: AbstractWidget, asked: _Arguments, draft: WidgetDraft
    ) -> AbstractWidget:
        """All in one call and one transaction, on the row as it is once it is locked."""
        using = router.db_for_write(type(widget), instance=widget)
        with transaction.atomic(using=using):
            rows = type(widget)._base_manager.using(using).select_for_update()
            row = rows.filter(pk=widget.pk).first()
            if row is None:
                raise _NotUpdated(WIDGET_REFUSAL)
            _refuse_moved(row, asked)
            written = save_widget(self._policy, request, draft, row)
            if self._keep is not None:
                self._keep(written, shown_files(draft.operations), request=request)
        return written


def _changes(widget: AbstractWidget, draft: WidgetDraft) -> dict[str, list[str]]:
    """What stopped being live, or never was, by the key of the answer that lists it."""
    changes = {"newlyUnbound": newly_unbound(widget, draft.operations, draft.actions)}
    if draft.recipe is None:
        return changes
    return changes | {
        "newlyFrozen": newly_frozen(widget, draft.recipe),
        "noLongerBound": no_longer_bound(widget, draft.recipe, widget_data(draft.operations)),
    }


def _refuse_moved(widget: AbstractWidget, asked: _Arguments) -> None:
    """A share leaves the version alone, so `..._shared_after_the_read_...` needs the scope."""
    if widget.version != asked["version"] or widget.scope != asked["scope"]:
        raise _NotUpdated(_MOVED)


def _call_at(messages: Sequence[ModelMessage], call_id: str | None) -> int:
    """Where the newest response that makes the call is, or 0."""
    return max(
        (
            at
            for at, message in enumerate(messages)
            for part in message.parts
            if isinstance(part, ToolCallPart) and part.tool_call_id == call_id
        ),
        default=0,
    )


def _returned_after_reading(
    messages: Sequence[ModelMessage], call_id: str | None, widget_id: str
) -> list[str]:
    """The calls answered since the last reading, newest first; none if it was of another widget."""
    earlier = messages[: _call_at(messages, call_id)]
    returned = [
        [part for part in message.parts if isinstance(part, ToolReturnPart)] for message in earlier
    ]
    readings = [
        (at, _read_id(part))
        for at, parts in enumerate(returned)
        for part in parts
        if part.tool_name == READ_WIDGET_TOOL_NAME
    ]
    if not readings or readings[-1][1] not in (None, widget_id):
        return []
    after = [part.tool_call_id for parts in returned[readings[-1][0] + 1 :] for part in parts]
    return after[::-1]


def _read_id(reading: ToolReturnPart) -> str | None:
    """The widget it answered, which a posted history has as text; ``None`` once compacted away."""
    answer = reading.content
    if isinstance(answer, str):
        try:
            answer = json.loads(answer)
        except ValueError:
            return None
    return answer.get("id") if isinstance(answer, dict) else None


def _edited(ctx: RunContext[Any], arguments: _Arguments) -> bool:
    """Whether they differ from what the model sent, as only an approval can make them."""
    shown = [
        _ARGUMENTS.validate_python({"title": None, **part.args_as_dict()})
        for part in ctx.messages[_call_at(ctx.messages, ctx.tool_call_id)].parts
        if isinstance(part, ToolCallPart) and part.tool_call_id == ctx.tool_call_id
    ]
    return shown[-1:] != [arguments]


__all__ = ["WidgetUpdater"]
