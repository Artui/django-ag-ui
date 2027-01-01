from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import warnings
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from contextlib import aclosing
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from hashlib import sha256
from itertools import accumulate, islice
from types import MappingProxyType
from typing import Any, Literal, cast
from uuid import uuid4

from ag_ui.core import (
    ActivityMessage,
    AssistantMessage,
    BaseEvent,
    Message,
    ReasoningMessage,
    RunErrorEvent,
    RunStartedEvent,
    ToolMessage,
    UserMessage,
)
from django.http import HttpRequest
from django_spec_agents import IdentifierTooLongError
from django_spec_agents.agent.types.agent_deps import AgentDeps
from django_spec_agents.persistence.anonymous_operation_error import AnonymousOperationError
from django_spec_agents.persistence.null_conversation_store import NullConversationStore
from django_spec_agents.persistence.types.conversation import Conversation
from django_spec_agents.persistence.types.conversation_store import ConversationStore
from django_spec_agents.persistence.types.run_outcome import RunOutcome
from django_spec_agents.persistence.types.run_store import RunStore
from django_spec_agents.persistence.types.run_waiting import RunWaiting
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.policy.audit.utils import (
    acting_user_id,
    agent_chain,
    impersonated_subject,
)
from django_spec_agents.types.agent_principal_kind import AGENT_PRINCIPAL_KIND
from pydantic_ai import Agent, CancellationToken, DeferredToolRequests, DeferredToolResults
from pydantic_ai.exceptions import RunCancelled, RunTimedOut
from pydantic_ai.messages import (
    BinaryContent,
    CompactionPart,
    FileUrl,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.ui._adapter import enqueued_messages_for_client, pending_tool_calls
from pydantic_ai.ui._utils import get_ui_message_id
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.address_digest import address_digest
from django_ag_ui.agent.announce_guides_offered import announce_guides_offered
from django_ag_ui.agent.asked_again import asked_again
from django_ag_ui.agent.began_thread import began_thread
from django_ag_ui.agent.build_client_context_toolset import build_client_context_toolset
from django_ag_ui.agent.build_untrusted_context import build_untrusted_context
from django_ag_ui.agent.calls_of import calls_of
from django_ag_ui.agent.changes_since import changes_since
from django_ag_ui.agent.compacted_away_turn import compacted_away_turn
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.continued_thread import continued_thread
from django_ag_ui.agent.drop_reasoning_events import drop_reasoning_events
from django_ag_ui.agent.enqueued_dump_adapter import EnqueuedDumpAdapter
from django_ag_ui.agent.event_timestamp import event_timestamp
from django_ag_ui.agent.every_copy import every_copy
from django_ag_ui.agent.guarded_stream import guarded_stream
from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.agent.heartbeat_stream import heartbeat_stream
from django_ag_ui.agent.history_prompts import history_prompts
from django_ag_ui.agent.host_changes_told import host_changes_told
from django_ag_ui.agent.inject_compaction_events import inject_compaction_events
from django_ag_ui.agent.inject_invalidation_events import inject_invalidation_events
from django_ag_ui.agent.inject_subagent_events import inject_subagent_events
from django_ag_ui.agent.is_compacted import is_compacted
from django_ag_ui.agent.is_compacted import is_compacted as _is_compacted
from django_ag_ui.agent.last_start import last_start
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.mark_client_prompts import MarkClientPrompts
from django_ag_ui.agent.mark_enqueued import MarkEnqueued
from django_ag_ui.agent.mark_waiting import mark_waiting
from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.once_resumable import OnceResumable
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.park_run import ParkRun
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.agent.run_thread import RunThread
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.serving_model_id import ServingModelId
from django_ag_ui.agent.shown_from import shown_from
from django_ag_ui.agent.stamp_approval_prompts import stamp_approval_prompts
from django_ag_ui.agent.stamp_connector_calls import stamp_connector_calls
from django_ag_ui.agent.stamp_parent_run_id import stamp_parent_run_id
from django_ag_ui.agent.steps_of import steps_of
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.tool_message_marker import ToolMessageMarker
from django_ag_ui.agent.types.continued_thread import ContinuedThread
from django_ag_ui.agent.types.delivery import Delivery
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.agent.types.untrusted_context_item import UntrustedContextItem
from django_ag_ui.agent.unanswered_calls import unanswered_calls
from django_ag_ui.agent.under_sent_ids import under_sent_ids
from django_ag_ui.agent.up_to_turn_of import up_to_turn_of
from django_ag_ui.agent.utils import (
    ERROR_CODE,
    IDENTIFIER_TOO_LONG_CODE,
    raise_escaped_cancel,
    without_answered_by,
)
from django_ag_ui.agent.with_client_prompts import with_client_prompts
from django_ag_ui.agent.with_deliveries import with_deliveries
from django_ag_ui.agent.with_history import with_history
from django_ag_ui.agent.with_host_changes import with_host_changes
from django_ag_ui.agent.with_new_turn import with_new_turn
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from django_ag_ui.agent.with_revocations import with_revocations
from django_ag_ui.agent.with_server_files import with_server_files
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.agent.without_kept_copies import without_kept_copies
from django_ag_ui.agent.without_lone_answers import without_lone_answers
from django_ag_ui.agent.without_server_files import without_server_files as _without_server_files
from django_ag_ui.agent.without_subagent_messages import without_subagent_messages
from django_ag_ui.agent.without_tool_messages import without_tool_messages
from django_ag_ui.agent.work_item_thread_error import WorkItemThreadError
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY
from django_ag_ui.mentions.posted_mentions import posted_mentions
from django_ag_ui.mentions.resolve_from_source import resolve_from_source
from django_ag_ui.mentions.resolve_mentions import resolve_mentions
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.persistence.saved_owner import saved_owner
from django_ag_ui.persistence.split_guides_offered import split_guides_offered
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.types.saved_run_mark import SavedRunMark
from django_ag_ui.persistence.utils import messages_to_jsonable
from django_ag_ui.persistence.with_host_texts import with_host_texts
from django_ag_ui.persistence.with_saved_run import with_saved_run

_logger = logging.getLogger("django_ag_ui.agent")


class AgentSession:
    """Per-run orchestration between the HTTP transport and the agent.

    Owns everything one AG-UI run needs after the transport has authenticated
    the request, parsed the ``RunAgentInput``, and built the agent — and before
    the response object exists: the ``AGUIAdapter`` (an ``OutcomeAGUIAdapter``,
    the stock one plus a tool call's outcome), the composed event stream
    (native → transformed → reasoning-filtered → encoded → disconnect-guarded),
    and persistence on all three of a run's exits — completed, failed and
    cancelled — the last two audited as well.

    Splitting it from [`DjangoAGUIView`][django_ag_ui.DjangoAGUIView]
    makes the streaming pipeline testable without a ``StreamingHttpResponse``
    (drive [`stream`][django_ag_ui.AgentSession.stream] directly) and keeps the
    SSE transport swappable — a future WebSocket transport reuses the session
    unchanged.

    A resumed or forked run passes the source run's snapshot as
    ``message_history``, which makes the history the server's: the run takes
    only the client's new turn from ``run_input``. ``source_messages`` is then
    the source thread's stored conversation, if there is one, and the snapshot's
    messages are stored under the ids it holds for them rather than fresh ones.
    ``goes_on_from`` says which stored thread the source run left, or began on: this run's
    thread is that one, the new turn, and this run's own steps.

    The session trusts ``run_input``. A caller that fills it from a client's post must
    first take out its ``pydantic_ai_file`` and ``pydantic_ai_uploaded_file``
    activities, as ``DjangoAGUIView`` does, or the client can give the model a file.

    Outside a resume, ``stored_messages`` is the thread's stored conversation: the
    save keeps each activity in it that the client left out of the messages it
    posted, as far as the posted turns agree with the stored ones. Where the post shows
    none of its turns, or only those since such a post, the ones ahead stay. ``stored_by`` says
    where such posts began, and is the run that stored the thread, which may have been killed.

    ``thread_stored`` says that the caller found their thread stored as they prepared the run. If it
    is deleted after that, the run does not save it anew, where the store has ``save_existing``.
    Without it, the run looks for the thread as it begins.

    With ``park``, a run that ends on deferred calls it names finishes ``WAITING``.

    ``guide_selection`` is the run's django-spec-agents ``GuideSelection`` when the mount
    has guides, else ``None``: what the run loads, offers and withholds, with each reason.

    ``mentions`` are the mount's [`MentionSource`][django_ag_ui.MentionSource]s: what the
    user messages mention is resolved once, as the run's user, inside the run, so a cancel and
    the run timeout reach it, and leads the run's client context. On the ``tool`` channel that
    happens when the model first calls ``get_client_context``. The agents an
    [`AgentMentionSource`][django_ag_ui.AgentMentionSource] resolves become the run's
    ``deps.mentioned_agents``, so those are asked for before the run on either channel.

    ``act`` is awaited once the run has started its stream, before the agent does: it takes
    ``deps`` and returns the ones the run goes on with, and if it raises the run ends there.
    """

    def __init__(
        self,
        agent: Agent[AgentDeps, Any],
        run_input: Any,
        request: HttpRequest,
        *,
        deps: AgentDeps,
        audit_logger: AuditLogger,
        config: AGUIConfig,
        conversation_store: ConversationStore,
        message_history: list[ModelMessage] | None = None,
        source_messages: list[Message] | None = None,
        goes_on_from: RunThread | None = None,
        stored_messages: list[Message] | None = None,
        stored_by: RunThread | None = None,
        thread_stored: bool = False,
        model: Any = None,
        instructions: str | None = None,
        toolsets: list[Any] | None = None,
        capabilities: list[Any] | None = None,
        timeout: float | None = None,
        deferred_tool_results: DeferredToolResults | None = None,
        park: ParkRun | None = None,
        parent_run_id: str | None = None,
        connector_calls: Mapping[str, Mapping[str, Any]] | None = None,
        connector_views: Mapping[str, list[str]] | None = None,
        connector_needs_connect: Mapping[str, Mapping[str, Any]] | None = None,
        guide_instructions: str = "",
        guide_selection: Any = None,
        guides_offered: Sequence[str] = (),
        offered_before: Sequence[str] = (),
        persist_partial: bool = True,
        mentions: Sequence[MentionSource] = (),
        act: Callable[[AgentDeps], Awaitable[AgentDeps]] | None = None,
    ) -> None:
        self._held, _ = split_saved_run(run_input.messages)
        run_input = run_input.model_copy(update={"messages": self._held})
        run_input = without_subagent_messages(run_input)
        self._posted = run_input.messages
        run_input = run_input.model_copy(update={"messages": without_tool_messages(self._posted)})
        self._agent = agent
        self._parent_run_id = parent_run_id
        self._run_input = run_input
        self._request = request
        # Per-run overrides, kept off the agent so one built agent serves every run.
        self._model = model
        self._instructions = instructions
        self._toolsets = toolsets
        self._connector_calls = connector_calls
        self._connector_views = connector_views
        self._connector_needs_connect = connector_needs_connect
        self._guide_instructions = guide_instructions
        self.guide_selection = guide_selection
        self._guides_offered = tuple(guides_offered)
        self._offered_before = tuple(offered_before)
        self._serving_model = ServingModelId()
        self._capabilities = [*(capabilities or []), *([] if park is None else [park])]
        self._capabilities.append(self._serving_model)
        known = goes_on_from if goes_on_from is not None else stored_by
        self._starts = known.starts if known is not None else ()
        stored = stored_messages or []
        at = shown_from(stored, self._posted, self._starts)
        self._ahead, self._stored_messages = stored[:at], stored[at:]
        turn = {m.id for m in continued_history([], run_input.messages)[1]}
        changed = known.changed if known is not None and (goes_on_from or self._ahead) else ()
        self._changed = tuple(change for change in changed if change.id not in turn)
        self._thread: ContinuedThread | None = None
        self._start: OnceResumable | None = None
        if self._step_persistence() is not None:
            self._start = OnceResumable(self._keep_request, self._store_start)
            self._capabilities.insert(0, self._start)
            self._capabilities.append(MarkEnqueued(message_history or ()))
            _, self._sent = continued_history(message_history or [], run_input.messages)
            results = any(isinstance(message, ToolMessage) for message in self._sent)
            approvals = bool(run_input.resume) or deferred_tool_results is not None
            self._answers = results or approvals
            self._thread = continued_thread(
                message_history, run_input.messages, self._sent, answers=self._answers
            )
            listed = [*self._thread.before, *self._thread.sent] if self._thread else None
            told = {change.id: change.now for change in self._changed if change.was}
            self._capabilities.append(MarkClientPrompts(listed, told))
        self._park = park
        self._waiting: tuple[RunWaiting, ...] = ()
        self._left: tuple[str, ...] = ()
        self._deps = deps
        self._audit_logger = audit_logger
        self._config = config
        self._conversation_store = conversation_store
        self._save_existing = getattr(conversation_store, "save_existing", None)
        self._was_stored: bool | None = thread_stored or None
        self._deleted = False
        self._persist_partial = persist_partial
        self._mentions = tuple(m for m in mentions if not isinstance(m, AgentMentionSource))
        self._agents = tuple(m for m in mentions if isinstance(m, AgentMentionSource))
        self._act = act
        asked_for, _stored = message_history, source_messages
        self._from = goes_on_from
        self._stored = {message.id for message in source_messages or ()}
        self._resumed = message_history or []
        self._source_messages = source_messages
        self._deferred_tool_results = deferred_tool_results
        self._prior: list[Message] | None = None
        if self._ahead and not self._stored_messages and stored_by and stored_by.began:
            self._resumed = [*stored_by.history]
            self._ahead = self._left_by(stored_by)
        self._base: list[Message] = []
        if message_history is not None:
            self._base = self._resumed_thread()
            message_history = self._read_before(message_history)
        self._message_history = message_history
        self._refusal = compacted_away_turn(
            asked_for,
            source_messages
            and [m for m in source_messages if not self._from or m.id not in self._from.asked],
            with_server_files(run_input.messages, source_messages or []),
            preserve_file_data=config.preserve_file_data,
        )
        self._timeout = timeout if timeout is not None else config.run_timeout_seconds
        self._token = CancellationToken()
        self._ended: RunOutcome | None = None
        self._audited = False
        self._forward_reasoning = config.forward_reasoning
        owner: Literal["client", "server"] = "client" if message_history is None else "server"
        self._adapter = self._adapter_for(run_input, owner)

    def _adapter_for(
        self, run_input: Any, history_owner: Literal["client", "server"]
    ) -> _ClientFilesAdapter:
        config = self._config
        return _ClientFilesAdapter(
            self._agent,
            run_input,
            manage_system_prompt=cast("Any", config.manage_system_prompt),
            manage_message_history=history_owner,
            allow_uploaded_files=config.allow_uploaded_files,
            include_usage=config.include_usage,
            preserve_file_data=config.preserve_file_data,
            serving_model=self._serving_model,
        )

    def stream(
        self, owner: RunOwner | None = None, *, detached: bool = False
    ) -> AsyncIterator[str]:
        """The encoded AG-UI event stream for this run, as its owner's subscriber.

        Encoding, the heartbeat and the disconnect guard are the subscriber's. On a
        disconnect the guard tells the owner: a ``detached`` run carries on, any other
        is cancelled, which closes the provider's stream and persists the partial.
        """
        owner = owner if owner is not None else self.own()
        encoded = self._adapter.encode_stream(owner.subscribe())
        if self._config.heartbeat_seconds > 0:
            encoded = heartbeat_stream(encoded, interval=self._config.heartbeat_seconds)
        return guarded_stream(encoded, on_cancel=owner.detach if detached else owner.cancel)

    def own(
        self, run_store: RunStore | None = None, *, live_runs: LiveRuns | None = None
    ) -> RunOwner:
        """The run's owner: the pipeline from the provider's stream to persist-on-error.

        Composed by hand (rather than ``adapter.run_stream``) so the owner keeps a
        reference to the *native* event stream, whose context manager owns the
        provider's streaming request, and to the sub-agent stage racing it.
        """
        transcript = RunTranscript()
        if self._refusal is not None:
            return self._refused_owner(transcript, run_store)
        sources = self._mentions or self._agents
        refs = posted_mentions(self._told_messages()) if sources else ()
        if self._act is None and not self._agents:
            native = self._native_events(self._mentioned_context(refs) if refs else None)
        else:
            native = self._acting_events(refs)
        marker = ToolMessageMarker()
        events = self._adapter.transform_stream(
            marker.watch(native),
            on_complete=self._on_complete(transcript),
            on_cancel=self._on_timeout(transcript),
        )
        events = marker.mark(events)
        events = stamp_parent_run_id(events, self._parent_run_id)
        if not self._forward_reasoning:
            events = drop_reasoning_events(events)
        events = inject_compaction_events(events)
        events = inject_invalidation_events(events)
        subagents = inject_subagent_events(events)
        events = subagents
        if self._config.approval_prompts:
            events = stamp_approval_prompts(
                events,
                prompts=self._config.approval_prompts,
                history=self._message_history or (),
                posted=self._run_input.messages,
            )
        if self._connector_calls is not None:
            events = stamp_connector_calls(
                events, self._connector_calls, self._connector_views, self._connector_needs_connect
            )
        events = announce_guides_offered(events, self._guides_offered)
        if self._persists():
            events = transcript.observe(events)
        return RunOwner(
            self._persist_on_error(events, transcript),
            native_events=native,
            racing_stages=(subagents,),
            on_cancel=self._on_cancel(transcript),
            on_failure=self._on_failure(transcript),
            ended=lambda: self._ended,
            waiting=lambda: self._waiting,
            token=self._token,
            run_store=run_store,
            request=self._request,
            thread_id=self._run_input.thread_id,
            run_id=self._run_input.run_id,
            run_input=self._run_input,
            live_runs=live_runs,
            preserve_file_data=self._config.preserve_file_data,
            began_on=self._began_on,
        )

    async def _acting_events(self, refs: Sequence[MentionRef]) -> AsyncIterator[Any]:
        """The run's events once it knows whom it acts as; a deleted thread is not saved again."""
        known: dict[MentionRef, str] = {}
        loop = asyncio.get_running_loop()
        began = loop.time()
        try:
            async with asyncio.timeout(self._timeout or None) as limit:
                if self._act is not None:
                    self._deps = await self._act(self._deps)
                for source in self._agents:
                    known |= await resolve_from_source(source, refs, self._request)
        except WorkItemThreadError:
            self._persist_partial = False
            raise
        except TimeoutError as error:
            if not limit.expired():
                raise RuntimeError("a lookup before the agent started timed out") from error
            raise RunTimedOut("the run timed out before its agent started") from error
        if self._agents:
            named = tuple(ref.id for ref in known if ref.kind == AGENT_PRINCIPAL_KIND)
            self._deps = replace(self._deps, mentioned_agents=named)
        told = self._mentioned_context(refs, known) if refs else None
        native = self._native_events(told, spent=loop.time() - began)
        async with aclosing(cast("Any", native)) as events:
            async for event in events:
                yield event

    def _native_events(self, told: _Told | None = None, *, spent: float = 0) -> AsyncIterator[Any]:
        block = self._client_context_block(None) if told is None else told
        native = self._adapter.run_stream_native(
            message_history=self._message_history,
            deferred_tool_results=self._deferred_tool_results,
            deps=self._deps,
            model=self._model,
            instructions=self._run_instructions(block),
            toolsets=self._run_toolsets(block),
            capabilities=self._capabilities,
            cancellation_token=self._token,
            timeout=self._timeout and max(self._timeout - spent, 0.001),
            run_id=self._run_input.run_id or None,
        )
        return raise_escaped_cancel(native)

    def _mentioned_context(
        self, refs: Sequence[MentionRef], known: Mapping[MentionRef, str] = MappingProxyType({})
    ) -> _Told:
        """The run's client context, resolving ``refs`` on the first ask, inside the run."""
        lock = asyncio.Lock()
        held: list[str | None] = []

        async def told() -> str | None:
            async with lock:
                if not held:
                    item = await resolve_mentions(refs, self._mentions, self._request, known=known)
                    held.append(self._client_context_block(item))
                return held[0]

        return told

    def _refused_owner(self, transcript: RunTranscript, run_store: RunStore | None) -> RunOwner:
        """An owner whose stream is only the refusal: the agent never runs, the row is untouched."""
        refused = self._refused_events()
        return RunOwner(
            self._persist_on_error(refused, transcript),
            native_events=refused,
            on_cancel=self._on_cancel(transcript),
            on_failure=self._on_failure(transcript),
            ended=lambda: self._ended,
            token=self._token,
            run_store=run_store,
            request=self._request,
            thread_id=self._run_input.thread_id,
            run_id=self._run_input.run_id,
        )

    async def _refused_events(self) -> AsyncIterator[BaseEvent]:
        yield RunStartedEvent(thread_id=self._run_input.thread_id, run_id=self._run_input.run_id)
        yield RunErrorEvent(message=self._refusal or "", code=ERROR_CODE)

    def _told_messages(self) -> list[Message]:
        """The posted messages, after the stored turns a resumed or forked run did not post."""
        if not self._source_messages:
            return self._run_input.messages
        return [*self._prior_messages(), *self._run_input.messages]

    def _client_context_block(self, mentions: UntrustedContextItem | None) -> str | None:
        """This run's fenced client context, naming the files of the turns before it too."""
        run_input = self._run_input.model_copy(update={"messages": self._told_messages()})
        return build_untrusted_context(
            run_input, config=self._config.run_context, mentions=mentions
        )

    def _run_instructions(self, block: str | _Told | None) -> list[Any] | str | None:
        """The operator instructions and loaded guides, then client context when it rides here."""
        parts: list[Any] = [text for text in (self._instructions, self._guide_instructions) if text]
        if self._config.run_context.delivery != "instructions":
            block = None
        if block is not None:
            parts.append(_instruction(block))
        return parts if block is not None or self._guide_instructions else self._instructions

    def _run_toolsets(self, block: str | _Told | None) -> list[Any] | None:
        """The session's toolsets, plus the client-context tool when this run has one."""
        added: list[Any] = []
        if self._config.run_context.delivery == "tool" and block is not None:
            added.append(
                build_client_context_toolset(block, mentions=bool(self._mentions or self._agents))
            )
        return [*(self._toolsets or []), *added] if added else self._toolsets

    async def _persist_on_error(
        self,
        events: AsyncIterator[BaseEvent],
        transcript: RunTranscript,
    ) -> AsyncIterator[BaseEvent]:
        """Pass ``events`` through, persisting the exchange if the run errors."""
        await self._look_for_thread()
        finalize = self._on_error(transcript)
        async for event in events:
            if isinstance(event, RunErrorEvent):
                await finalize(event.message, persist=event.code != IDENTIFIER_TOO_LONG_CODE)
                event = self._client_facing_error(event)
            yield event

    def _client_facing_error(self, event: RunErrorEvent) -> RunErrorEvent:
        """``event`` with its exception text withheld, unless detail is opted in."""
        if event.code == IDENTIFIER_TOO_LONG_CODE or self._refusal is not None:
            return event
        return self._without_detail(event)

    def _without_detail(self, event: RunErrorEvent) -> RunErrorEvent:
        if self._config.tool_failure.include_detail:
            return event
        return event.model_copy(
            update={"message": "The run failed. The failure has been recorded."}
        )

    async def _keep_request(self, messages: Sequence[ModelMessage]) -> bool:
        """Save the history of the run's first request, to resume from if nothing comes of it."""
        if pending_tool_calls(messages) or self._begins_anew():
            return False
        try:
            return await self._save_snapshot(messages, "complete")
        except Exception:
            _logger.exception("the request of run %s was not stored", self._run_input.run_id)
            return False

    async def _store_start(self) -> None:
        """Store the thread with the new turn, so a resume of this run only adds its steps."""
        save = self._message_saver(began=True)
        if save is None or not self._persist_partial or self._begins_anew():
            return
        try:
            await save(self._with_offered(self._prior_messages(), []))
        except Exception:
            _logger.exception("the start of run %s was not stored", self._run_input.run_id)

    def _begins_anew(self) -> bool:
        """Whether the post replaces a stored thread it shows neither the start nor an answer of."""
        held = [m for m in self._stored_messages if not isinstance(m, ActivityMessage)]
        known = {m.id for at, m in enumerate(held) if not at or isinstance(m, AssistantMessage)}
        return bool(known) and known.isdisjoint(m.id for m in self._posted)

    def _resumed_thread(self) -> list[Message]:
        """The stored thread this run goes on from; the model's history where none was given."""
        if self._from is not None:
            left = self._left_by(self._from)
            if self._from.began:
                return left
            return with_host_texts(left, self._changed, self._source_messages or ())
        if self._source_messages is not None:
            return [*self._source_messages]
        return strip_binary_content(with_deliveries(self._dumped(self._resumed)[0]))

    def _read_before(self, history: list[ModelMessage]) -> list[ModelMessage]:
        """What the model reads ahead of the turn, as a host left what it was told."""
        turn = continued_history([], self._run_input.messages)[1]
        name = asked_again(self._thread, turn)
        thread = self._base[self._first_read() :]
        at = self._place_of(name, history, thread)
        if name is None:
            return self._as_a_host_left_it(history, thread)
        stored = bool(self._source_messages)
        if (kept := with_prompts_ahead(history, name, stored=stored)) is not None:
            return self._as_a_host_left_it(kept, thread[:at])
        asked = [message.id for message in thread if isinstance(message, UserMessage)]
        listed = {prompt.id for prompt in thread_prompts_of(history) or ()}
        if name not in listed or name not in asked:
            return self._as_a_host_left_it(history, thread)
        return with_revocations(history, self._loaded(thread[:at]))

    def _first_read(self) -> int:
        """Where in the thread the model of the resumed run began to read."""
        names = {prompt.id for prompt in thread_prompts_of(self._resumed) or ()}
        thread = self._base
        at = next((at for at, m in enumerate(thread) if m.id in names), len(thread))
        return last_start(thread, self._starts, at)

    def _place_of(
        self, name: str | None, history: Sequence[ModelMessage], thread: Sequence[Message]
    ) -> int:
        """Where the prompt ``name`` stands in ``thread``, or stood before a host took it out."""
        listed = [prompt.id for prompt in thread_prompts_of(history) or ()]
        names = {name, *(listed[listed.index(name) :] if name in listed else ())}
        return next((at for at, m in enumerate(thread) if m.id in names), len(thread))

    def _as_a_host_left_it(
        self, history: list[ModelMessage], thread: list[Message]
    ) -> list[ModelMessage]:
        """A summary may tell of the text a host changed, so ``thread`` is read in place of one."""
        told = host_changes_told(history)
        first = self._first_read()
        read = changes_since(self._changed, self._base, first, self._starts)
        todo = [one for one in read if one.was and told.get(one.id, "") != one.now]
        if not todo:
            return history
        made, unsure = with_host_changes(history, todo, thread, self._prompt_read)
        if not unsure:
            return made
        calls = {call.tool_call_id for call in pending_tool_calls(made)}
        since = len(made)
        if calls:
            since = max(at for at, m in enumerate(made) if isinstance(m, ModelResponse))
        tail = made[since:]
        waits = (at for at, m in enumerate(thread) if any(c.id in calls for c in calls_of(m)))
        ahead = thread[: next(waits, len(thread))]
        ends = {message_key(message) for message, _ in self._copies(tail)}
        while ahead and _is_answer(ahead[-1]) and message_key(ahead[-1]) in ends:
            ahead.pop()
        added = {change.id for change in self._changed if not change.was}
        read = self._loaded([message for message in ahead if message.id not in added])
        return with_revocations(history, [*read, *tail])

    def _prompt_read(self, prompt: Message) -> UserPromptPart | None:
        parts = [part for message in self._loaded([prompt]) for part in message.parts]
        return next((part for part in parts if isinstance(part, UserPromptPart)), None)

    def _loaded(self, thread: list[Message]) -> list[ModelMessage]:
        """The stored ``thread`` as the model reads it, as untrusted as when a client posts it."""
        thread = _without_lone_results(_without_calls_before_a_prompt(thread))
        run_input = self._run_input.model_copy(update={"messages": thread})
        messages = without_tool_messages(without_subagent_messages(run_input).messages)
        adapter = self._adapter_for(run_input.model_copy(update={"messages": messages}), "client")
        return adapter.sanitize_messages(adapter.messages)

    def _left_by(self, run: RunThread) -> list[Message]:
        """The thread ``run`` left: the stored one it began on, then its own steps."""
        waiting = {call.tool_call_id for call in pending_tool_calls(self._resumed)}
        posted = self._run_input.messages
        waiting |= {m.tool_call_id for m in posted if isinstance(m, ToolMessage)}
        named = accumulate((m.run_id for m in self._resumed), lambda last, now: now or last)
        runs = zip(self._resumed, named, strict=True)
        whole = [replace(m, run_id=by) for m, by in runs]
        told = [message for message, _ in self._copies(self._resumed)]
        own = [m for m in whole if m.run_id == run.run_id]
        made = self._copies(own, known=run.messages or ())
        at = next((at for at, (m, _) in enumerate(made) if _is_answer(m)), len(made))
        asks = next(
            (n for n, (m, sent) in enumerate(made) if sent and isinstance(m, UserMessage)), 0
        )
        asks = min(asks, at)
        answered = waiting | {m.tool_call_id for m, _ in made if isinstance(m, ToolMessage)}

        def after(thread: Sequence[Message]) -> list[Message]:
            ids = {m.id for m in thread}
            own = made[asks:]
            marked = [(m, (m.metadata or {}).get(Delivery.KEY)) for m, sent in own if not sent]
            early = {m.id for m, _ in made[:at]}
            mine = [m for m, by in marked if by or m.id not in early]
            again = {m.id for m, by in marked if by and by.enqueue_id in ids}
            mine = [m for m in mine if m.id not in ids | again]
            return steps_of(run.transcript, mine, waiting=waiting, told=told)

        if run.messages is not None:
            if run.saved:
                return [*run.messages]
            if run.began:
                return [*run.messages, *after(run.messages)]
            held = {message_key(m) for m in run.messages}
            steps = after([])
            notes = {m.id for m in steps if isinstance(m, ActivityMessage)}
            lacks = bool(notes - {m.id for m in run.messages})
            stored = bool(steps) and message_key(steps[-1]) in held
            called = [m for m in steps if calls_of(m) or isinstance(m, ToolMessage)]
            stored = stored and all(message_key(m) in held for m in called)
            ids = {m.id for m in run.messages}
            if run.transcript is not None and steps:
                stored = steps[-1].id in ids
            elif stored:
                known = thread_prompts_of(self._resumed) is not None
                copies = [m for m, sent in self._copies(self._resumed) if sent or not known]
                copies = [m for m in copies if Delivery.KEY not in (m.metadata or {})]
                prompts = [m.id for m in copies if isinstance(m, UserMessage)]
                stored = {*prompts[-1:]} <= ids
            asked = unanswered_calls(steps)
            listed = {one.id for one in (thread_prompts_of(self._resumed) or ())[-1:]}
            last = [m for m in run.messages if m.id in listed]
            row = up_to_turn_of(run.messages, [*last, *run.sent, *(m for m, _ in made)], asked)
            still_in_row = not ids.issuperset(m.id for m in run.sent)
            if not steps or (stored and (still_in_row or not lacks)):
                return row
            if run.transcript is None and not stored:
                return self._with_history(run.messages, whole, waiting)
            if run.copy is None or stored:
                row = row if stored else run.messages
                return self._as_sent(run, row, whole, made, answered, after, lacks=lacks)
        if run.copy is not None:
            given = [*(self._source_messages or []), *posted, *told, *run.sent]
            thread = began_thread(run.copy, given, posted)
            return [*thread, *after(thread)]
        if run.sent:
            row = self._source_messages or []
            return self._as_sent(run, row, whole, made, answered, after, lacks=False)
        return self._with_history(self._source_messages or [], whole, waiting)

    def _as_sent(
        self,
        run: RunThread,
        row: Sequence[Message],
        whole: Sequence[ModelMessage],
        made: Sequence[tuple[Message, bool]],
        answered: Collection[str],
        after: Callable[[Sequence[Message]], list[Message]],
        *,
        lacks: bool,
    ) -> list[Message]:
        """The stored turns ahead of ``run``, then what it was sent and its steps."""
        sent = run.sent or [m for m, sent in made if sent and isinstance(m, UserMessage)]
        if lacks:
            kept = [*row]
        else:
            kept = self._with_history(row, [m for m in whole if m.run_id != run.run_id], answered)
        kept, new = with_new_turn(kept, sent, waiting=answered, resumes=True)
        return [*kept, *new, *after([*kept, *new])]

    def _with_history(
        self, row: Sequence[Message], history: Sequence[ModelMessage], waiting: Collection[str]
    ) -> list[Message]:
        listed = thread_prompts_of(self._resumed) or ()
        compacted = is_compacted(self._resumed)
        run = self._from
        unmarked = run is not None and run.messages is not None
        return with_history(
            row,
            self._copies(history, known=row),
            listed,
            compacted=compacted,
            waiting=waiting,
            unmarked=unmarked,
        )

    def _began_on(self) -> list[Message]:
        thread = self._prior_messages()
        if self._message_history is not None:
            row = self._source_messages or []
            files = self._config.preserve_file_data
            _, new_turn = continued_history([], self._posted, preserve_file_data=files)
            first = next((m.id for m in row if not isinstance(m, ActivityMessage)), None)
            whole = first is None or any(m.id == first for m in self._posted)
            if whole and len(new_turn) < len(without_tool_messages(self._posted)):
                thread = with_stored_activities(self._posted, row)
        thread = split_guides_offered(thread)[0]
        # A client holds a sub-agent's messages too, which the run is not told.
        for at, message in enumerate(self._held):
            if message.subagent_run_id is not None:
                before = {m.id for m in self._held[max(at - 1, 0) : at]}
                place = next((i for i, m in enumerate(thread, 1) if m.id in before), 0)
                thread.insert(place, message)
        return thread

    def _prior_messages(self) -> list[Message]:
        """Everything before this run's own output, in the client's own shape."""
        if self._prior is None:
            if self._message_history is None:
                stored = without_lone_answers(self._stored_messages, self._posted)
                own = with_stored_activities(self._posted, stored)
                self._prior = [*self._ahead, *_beside(self._ahead, own)]
            else:
                _, turn = continued_history([], self._run_input.messages)
                turn = [message for message in turn if not _is_picture(message)]
                kept, added = with_new_turn(
                    self._base,
                    turn,
                    waiting={call.tool_call_id for call in pending_tool_calls(self._resumed)},
                    resumes=bool(self._run_input.resume) or self._deferred_tool_results is not None,
                )
                self._prior = [*kept, *(without_answered_by(message) for message in added)]
        return self._prior

    def _dumped(
        self, history: Sequence[ModelMessage]
    ) -> tuple[list[Message], dict[str, SaidPrompt]]:
        """``history`` as the row may hold it, and what each of its prompts says in full."""
        shown = self._for_client(_without_compactions(history))
        files = self._config.preserve_file_data
        dumped = EnqueuedDumpAdapter.dump_messages(shown, preserve_file_data=files)
        named = under_sent_ids(dumped)
        return _without_server_files(shown, named), history_prompts(shown, named)

    def _copies(
        self, history: Sequence[ModelMessage], *, known: Sequence[Message] = ()
    ) -> list[tuple[Message, bool]]:
        """``history`` as messages, a call or result of ``known`` under the id it has there."""
        calls = [m for m in known if calls_of(m) or isinstance(m, ToolMessage)]
        ids = {message_key(m): m.id for m in calls}
        copies = every_copy(self._dumped(history)[0])
        return [(m.model_copy(update={"id": ids.get(message_key(m), m.id)}), s) for m, s in copies]

    def _for_client(self, messages: Sequence[ModelMessage]) -> list[ModelMessage]:
        """``messages`` as the stored copy may hold them: the rule the live stream applies."""
        mode = cast("Any", self._config.manage_system_prompt)
        return enqueued_messages_for_client(messages, manage_system_prompt=mode)

    def _with_offered(self, prior: list[Message], new: list[Message]) -> list[Message]:
        """``prior`` then ``new``, with one record of every guide the thread's runs offered."""
        prior = split_guides_offered(prior)[0]
        names = [*self._offered_before, *self._guides_offered]
        if not names:
            return [*prior, *new]
        record = ActivityMessage(
            id=f"guides-offered-{self._run_input.thread_id}",
            role="activity",
            activity_type=GUIDES_OFFERED_EVENT_NAME,
            content={"names": list(dict.fromkeys(names))},
        )
        return [*prior, record, *new]

    def _on_complete(self, transcript: RunTranscript) -> Callable[[Any], Awaitable[None]] | None:
        """The adapter's ``on_complete`` callback: note a park, then persist the conversation."""
        save = self._message_saver()
        if save is None and self._park is None:
            return None

        async def _on_complete(result: Any) -> None:
            if isinstance(result.output, DeferredToolRequests):
                self._left = tuple(call.tool_call_id for call in result.output.calls)
            if self._park is not None and isinstance(result.output, DeferredToolRequests):
                self._waiting = self._park.waiting(result.output)
                if self._waiting:
                    self._ended = RunOutcome.WAITING
                await self._snapshot_open_end(result.all_messages())
            if save is None:
                return
            posted = {message.id for message in self._posted}
            made = without_kept_copies(_without_earlier_prompts(result, posted))
            dumped = OutcomeAGUIAdapter.dump_messages(
                self._for_client(made),
                preserve_file_data=self._config.preserve_file_data,
            )
            compacted = _is_compacted(result.all_messages())
            new = strip_binary_content(transcript.with_streamed_steps(dumped, compacted=compacted))
            await save(self._with_offered(self._prior_messages(), new))
            if self._deleted:
                # The delete ended the thread's waits, so this run leaves none to answer.
                self._ended, self._waiting = None, ()

        return _on_complete

    async def _snapshot_open_end(self, messages: list[ModelMessage]) -> None:
        """Save a history ending on open calls as interrupted, which ``StepPersistence`` skips."""
        await self._save_snapshot(mark_waiting(messages, self._waiting), "interrupted")

    async def _save_snapshot(
        self, messages: Sequence[ModelMessage], state: Literal["complete", "interrupted"]
    ) -> bool:
        """Save a copy, which the run cannot change; false where the run records no steps."""
        persistence = self._step_persistence()
        if persistence is None or persistence.run_id is None:
            return False
        from pydantic_ai_harness.step_persistence import ContinuableSnapshot  # noqa: PLC0415 - optional dependency

        await persistence.store.save_snapshot(
            ContinuableSnapshot(
                run_id=persistence.run_id,
                step_index=sum(isinstance(m, ModelResponse) for m in messages),
                messages=deepcopy([*messages]),
                conversation_id=self._run_input.thread_id,
                parent_run_id=persistence.parent_run_id,
                agent_name=persistence.agent_name,
                state=state,
            )
        )
        return True

    def _step_persistence(self) -> Any:
        """The harness capability that writes this run's step snapshots, if it has one."""
        try:
            from pydantic_ai_harness.step_persistence import StepPersistence  # noqa: PLC0415 - optional dependency
        except ImportError:
            return None
        return next((c for c in self._capabilities if isinstance(c, StepPersistence)), None)

    def _persists(self) -> bool:
        """Whether this run has anywhere to store what it produces."""
        return not isinstance(self._conversation_store, NullConversationStore)

    def _message_saver(
        self, *, began: bool = False
    ) -> Callable[[list[Message]], Awaitable[None]] | None:
        """A closure persisting AG-UI messages to the configured store."""
        if not self._persists():
            return None
        thread_id: str = self._run_input.thread_id
        run_id: str = self._run_input.run_id
        asked = tuple(m.id for m in self._run_input.messages if m.id not in self._stored)
        if self._from is not None:
            asked = (*self._from.asked, *asked)
        owner_id = saved_owner(self._request)
        ahead = {message.id for message in self._ahead}

        async def _save(messages: list[Message]) -> None:
            if not self._config.store_file_data:
                messages = without_file_activities(messages, (FILE_ACTIVITY_TYPE,))
            new = (m.id for m in messages if m.id not in ahead)
            starts = (*self._starts, *islice(new, 1)) if ahead else self._starts
            waits = tuple(one.tool_call_id for one in self._waiting if one.kind != "external")
            left = tuple(call for call in self._left if call not in waits)
            conversation = Conversation(
                # The AG-UI wire shape is serialised here, not in the substrate.
                thread_id=thread_id,
                messages=messages_to_jsonable(
                    with_saved_run(
                        messages,
                        SavedRunMark(
                            run_id,
                            began=began,
                            asked=asked,
                            changed=self._changed,
                            starts=starts,
                            waits=waits,
                            left=left,
                        ),
                    )
                ),
                owner_id=owner_id,
            )
            try:
                await self._save_thread(conversation)
            except AnonymousOperationError:
                return

        return _save

    async def _look_for_thread(self) -> None:
        """Note whether the thread is stored as the run begins; the save asks where this cannot."""
        if self._was_stored or not callable(self._save_existing):
            return
        try:
            self._was_stored = await self._thread_is_stored()
        except AnonymousOperationError:
            return
        except Exception:
            _logger.exception("run %s could not look for its thread", self._run_input.run_id)

    async def _thread_is_stored(self) -> bool:
        thread_id = self._run_input.thread_id
        return await self._conversation_store.exists(thread_id, request=self._request)

    async def _save_thread(self, conversation: Conversation) -> None:
        """Save the thread, unless it was stored before and is deleted now."""
        store, request = self._conversation_store, self._request
        if not callable(self._save_existing):
            await store.save(conversation, request=request)
            return
        if self._was_stored is None:
            self._was_stored = await self._thread_is_stored()
        if self._was_stored:
            self._deleted = not await self._save_existing(conversation, request=request)
            return
        await store.save(conversation, request=request)
        self._was_stored = True

    def _run_finalizer(self, transcript: RunTranscript) -> Callable[..., Awaitable[None]]:
        """Persist the partial exchange and audit the run, given a reason."""
        save = self._message_saver()
        audit = self._audit_logger
        started = time.perf_counter()
        run_ref = json.dumps(
            {"run_id": self._run_input.run_id, "thread_id": self._run_input.thread_id},
            sort_keys=True,
        )
        ip_address = self._request.META.get("REMOTE_ADDR")

        async def _finalize(error: str, *, persist: bool = True) -> None:
            # A refused id is never saved; a cancel reaches here unchecked, so suppress the refusal.
            try:
                if save is not None and persist and self._persist_partial and self._refusal is None:
                    with contextlib.suppress(IdentifierTooLongError):
                        partial = strip_binary_content(transcript.messages())
                        await save(self._with_offered(self._prior_messages(), partial))
            finally:
                if not self._audited:
                    self._audited = True
                    record(error)

        def record(error: str) -> None:
            audit.record(
                AuditEvent(
                    tool_name="agent.run",
                    arguments_repr=run_ref,
                    duration_ms=(time.perf_counter() - started) * 1000.0,
                    success=False,
                    error=error,
                    ip_address=ip_address,
                    chain=agent_chain(self._deps),
                    impersonated=impersonated_subject(self._deps),
                    user_id=acting_user_id(self._deps),
                ),
            )

        return _finalize

    def _on_cancel(self, transcript: RunTranscript) -> Callable[[], Awaitable[None]]:
        """The guard's ``on_cancel``: persist the partial exchange, then audit."""
        finalize = self._run_finalizer(transcript)

        async def _on_cancel() -> None:
            await finalize("cancelled: client disconnected mid-run")

        return _on_cancel

    def _on_timeout(self, transcript: RunTranscript) -> Callable[[RunCancelled], Awaitable[None]]:
        """The adapter's ``on_cancel``: persist the partial exchange, then audit."""
        finalize = self._run_finalizer(transcript)

        async def _on_timeout(cancelled: RunCancelled) -> None:
            timed_out = isinstance(cancelled, RunTimedOut)
            self._ended = RunOutcome.TIMED_OUT if timed_out else RunOutcome.CANCELLED
            await finalize("cancelled: run timed out" if timed_out else "cancelled: run stopped")

        return _on_timeout

    def _on_error(self, transcript: RunTranscript) -> Callable[..., Awaitable[None]]:
        """The ``RUN_ERROR`` counterpart: persist the partial exchange, then audit."""
        finalize = self._run_finalizer(transcript)

        async def _on_error(message: str, *, persist: bool = True) -> None:
            await finalize(f"run failed: {message}", persist=persist)

        return _on_error

    def _on_failure(
        self, transcript: RunTranscript
    ) -> Callable[[Exception], Awaitable[RunErrorEvent]]:
        """The owner's ``on_failure``: persist and audit, then the ``RUN_ERROR`` the client gets."""
        finalize = self._run_finalizer(transcript)

        async def _on_failure(error: Exception) -> RunErrorEvent:
            try:
                await finalize(f"run failed: {error}")
            except (Exception, asyncio.CancelledError):
                _logger.exception("django-ag-ui: error while finalizing a failed run")
            failed = RunErrorEvent(message=str(error), code=ERROR_CODE, timestamp=event_timestamp())
            return self._without_detail(failed)

        return _on_failure


_Told = Callable[[], Awaitable[str | None]]


def _beside(ahead: Sequence[Message], posted: Sequence[Message]) -> list[Message]:
    """``posted`` to follow ``ahead``: a turn whose id that has gets a new one, the rest go."""
    ids = {message.id for message in ahead}
    said = UserMessage | AssistantMessage | ReasoningMessage | ToolMessage
    return [
        message if message.id not in ids else message.model_copy(update={"id": str(uuid4())})
        for message in posted
        if message.id not in ids or isinstance(message, said)
    ]


def _without_calls_before_a_prompt(thread: Sequence[Message]) -> list[Message]:
    """A compaction keeps the first prompt, and may keep a result sent with it but not its call."""
    first = next((n for n, m in enumerate(thread) if isinstance(m, UserMessage)), len(thread))
    ahead = [m for m in thread[:first] if not calls_of(m) and not isinstance(m, ToolMessage)]
    return [*ahead, *thread[first:]]


def _without_lone_results(thread: Sequence[Message]) -> list[Message]:
    """A host may take out the message that made a call, and leave its result."""
    made = {call.id for message in thread for call in calls_of(message)}
    return [m for m in thread if not isinstance(m, ToolMessage) or m.tool_call_id in made]


def _is_answer(message: Message) -> bool:
    """Whether the model said, thought or drew ``message``."""
    return _is_picture(message) or isinstance(message, AssistantMessage | ReasoningMessage)


def _is_picture(message: Message) -> bool:
    """Whether ``message`` is a file the model made."""
    return isinstance(message, ActivityMessage) and message.activity_type == FILE_ACTIVITY_TYPE


_FED_BACK = frozenset({"tool-return", "retry-feedback"})
_CLIENT_FILES = CLIENT_FILES_KEY
_CLIENT_METADATA = CLIENT_METADATA_KEY


@dataclass
class _ClientFilesAdapter(OutcomeAGUIAdapter):
    """Marks each request it loads with the client's files and message metadata."""

    @classmethod
    def load_messages(cls, messages: Sequence[Message], **kwargs: Any) -> list[ModelMessage]:
        loaded = super().load_messages(messages, **kwargs)
        sent = {m.id: m.metadata for m in messages if isinstance(m, UserMessage)}
        for message in loaded:
            if (held := sent.get(get_ui_message_id(message) or "")) is not None:
                message.metadata = {**(message.metadata or {}), _CLIENT_METADATA: held}
            metadata = message.metadata or {}
            # A request already marked came out of an enqueued-messages activity (server bytes).
            digests = [] if _CLIENT_FILES in metadata else _client_files(message)
            if digests or _CLIENT_FILES in metadata:
                message.metadata = {**metadata, _CLIENT_FILES: digests}
        return with_client_prompts(loaded, messages, partial(super().load_messages, **kwargs))

    def sanitize_messages(
        self, messages: Sequence[ModelMessage], **kwargs: Any
    ) -> list[ModelMessage]:
        """Drop the client's system prompts too, which pydantic-ai 2.84 quotes to the model."""
        if self.manage_system_prompt == "server":
            messages = _without_system_prompts(messages)
        return super().sanitize_messages(messages, **kwargs)


def _without_system_prompts(messages: Sequence[ModelMessage]) -> list[ModelMessage]:
    """``messages`` less their system prompts, warning once; a request left empty goes upstream."""
    kept = [
        replace(message, parts=[p for p in message.parts if not isinstance(p, SystemPromptPart)])
        for message in messages
    ]
    if any(len(new.parts) < len(old.parts) for new, old in zip(kept, messages, strict=True)):
        warnings.warn(
            "Parts carrying the system voice were stripped from the client-submitted messages: "
            "system prompts, which a client can forge as easily as a round-trip brings them back. "
            "Set the MANAGE_SYSTEM_PROMPT setting to 'client' only when the client is trusted to "
            "own the system prompt.",
            UserWarning,
            stacklevel=3,
        )
    return kept


def _instruction(block: str | _Told) -> Any:
    """``block`` as an instruction: a plain one, or an async one that resolves on first use."""
    if isinstance(block, str):
        return lambda _ctx: block

    async def told(_ctx: Any) -> str | None:
        return await block()

    return told


def _without_earlier_prompts(result: Any, posted: Collection[str]) -> list[ModelMessage]:
    """The result's new messages, past the prompts a compaction copied from before the run."""
    new: list[ModelMessage] = result.new_messages()
    start = max((i + 1 for i, m in enumerate(new) if get_ui_message_id(m) in posted), default=0)
    while start < len(new) and _is_earlier(new[start], result.run_id):
        start += 1
    return new[start:]


def _is_earlier(message: ModelMessage, run_id: str) -> bool:
    """Whether ``message`` is a request another run made, or a merge of them, and no result."""
    return (
        isinstance(message, ModelRequest)
        and message.run_id != run_id
        and not any(isinstance(part, ToolReturnPart) for part in message.parts)
    )


def _without_compactions(history: Sequence[ModelMessage]) -> list[ModelMessage]:
    """``history`` without what a strategy wrote for the model; a provider's own was streamed."""
    return [
        replace(message, parts=[p for p in message.parts if not isinstance(p, CompactionPart)])
        if isinstance(message, ModelRequest)
        else message
        for message in history
    ]


def _client_files(message: ModelMessage) -> list[str]:
    """What names each file in the user prompts of ``message``: its digest, or its address's."""
    return [
        sha256(item.data).hexdigest()
        if isinstance(item, BinaryContent)
        else address_digest(item.url)
        for part in message.parts
        if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
        for item in part.content
        if isinstance(item, (BinaryContent, FileUrl))
    ]


__all__ = ["AgentSession"]
