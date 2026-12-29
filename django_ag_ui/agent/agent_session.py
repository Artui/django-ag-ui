from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import warnings
from collections import Counter
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from contextlib import aclosing
from dataclasses import dataclass, replace
from functools import partial
from hashlib import sha256
from itertools import accumulate, dropwhile, takewhile
from types import MappingProxyType
from typing import Any, cast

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
from django_spec_agents.persistence.utils import owner_id_for, resolve_owner_id
from django_spec_agents.policy.audit.types.audit_event import AuditEvent
from django_spec_agents.policy.audit.types.audit_logger import AuditLogger
from django_spec_agents.policy.audit.utils import agent_chain, impersonated_subject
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
from pydantic_ai.ui._utils import get_ui_message_id, set_ui_message_id
from pydantic_ai.ui.ag_ui._utils import FILE_ACTIVITY_TYPE

from django_ag_ui.agent.address_digest import address_digest
from django_ag_ui.agent.announce_guides_offered import announce_guides_offered
from django_ag_ui.agent.build_client_context_toolset import build_client_context_toolset
from django_ag_ui.agent.build_untrusted_context import build_untrusted_context
from django_ag_ui.agent.client_prompts_of import client_prompts_of
from django_ag_ui.agent.compacted_away_turn import compacted_away_turn
from django_ag_ui.agent.continued_history import continued_history
from django_ag_ui.agent.continued_thread import continued_thread
from django_ag_ui.agent.drop_reasoning_events import drop_reasoning_events
from django_ag_ui.agent.enqueued_dump_adapter import EnqueuedDumpAdapter
from django_ag_ui.agent.enqueued_parts import enqueued_parts
from django_ag_ui.agent.event_timestamp import event_timestamp
from django_ag_ui.agent.file_digest import file_digest
from django_ag_ui.agent.full_transcript import full_transcript
from django_ag_ui.agent.guarded_stream import guarded_stream
from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME
from django_ag_ui.agent.heartbeat_stream import heartbeat_stream
from django_ag_ui.agent.history_prompts import history_prompts
from django_ag_ui.agent.inject_compaction_events import inject_compaction_events
from django_ag_ui.agent.inject_invalidation_events import inject_invalidation_events
from django_ag_ui.agent.inject_subagent_events import inject_subagent_events
from django_ag_ui.agent.is_compacted import is_compacted as _is_compacted
from django_ag_ui.agent.is_joined import is_joined
from django_ag_ui.agent.is_unbranched import is_unbranched
from django_ag_ui.agent.keeps_turns_stored_since import keeps_turns_stored_since
from django_ag_ui.agent.lend_answered_by import lend_answered_by
from django_ag_ui.agent.lend_stored_ids import lend_stored_ids
from django_ag_ui.agent.live_runs import LiveRuns
from django_ag_ui.agent.mark_client_prompts import MarkClientPrompts
from django_ag_ui.agent.mark_enqueued import MarkEnqueued
from django_ag_ui.agent.mark_waiting import mark_waiting
from django_ag_ui.agent.message_key import message_key
from django_ag_ui.agent.outcome_agui_adapter import OutcomeAGUIAdapter
from django_ag_ui.agent.park_run import ParkRun
from django_ag_ui.agent.proven_run import proven_run
from django_ag_ui.agent.run_owner import RunOwner
from django_ag_ui.agent.run_transcript import RunTranscript
from django_ag_ui.agent.said_prompts import said_prompts
from django_ag_ui.agent.serving_model_id import ServingModelId
from django_ag_ui.agent.settled_thread import settled_thread
from django_ag_ui.agent.stamp_approval_prompts import stamp_approval_prompts
from django_ag_ui.agent.stamp_connector_calls import stamp_connector_calls
from django_ag_ui.agent.stamp_parent_run_id import stamp_parent_run_id
from django_ag_ui.agent.strip_binary_content import strip_binary_content
from django_ag_ui.agent.thread_prompts_of import thread_prompts_of
from django_ag_ui.agent.to_changed_files import to_changed_files
from django_ag_ui.agent.tool_message_marker import ToolMessageMarker
from django_ag_ui.agent.types.client_prompt import ClientPrompt
from django_ag_ui.agent.types.continued_thread import ContinuedThread
from django_ag_ui.agent.types.logged_thread import LoggedThread
from django_ag_ui.agent.types.noted_run import NotedRun
from django_ag_ui.agent.types.said_prompt import SaidPrompt
from django_ag_ui.agent.types.saved_run import SavedRun
from django_ag_ui.agent.types.sent_prompt import SentPrompt
from django_ag_ui.agent.types.settled_run import SettledRun
from django_ag_ui.agent.types.thread_prompt import ThreadPrompt
from django_ag_ui.agent.types.unsaved_run import UnsavedRun
from django_ag_ui.agent.types.untrusted_context_item import UntrustedContextItem
from django_ag_ui.agent.under_sent_ids import under_sent_ids
from django_ag_ui.agent.unsaved_since import unsaved_since
from django_ag_ui.agent.utils import (
    ERROR_CODE,
    IDENTIFIER_TOO_LONG_CODE,
    answered_calls,
    raise_escaped_cancel,
    without_answered_by,
)
from django_ag_ui.agent.with_client_prompts import with_client_prompts
from django_ag_ui.agent.with_listed_prompts import with_listed_prompts
from django_ag_ui.agent.with_logged_notes import with_logged_notes
from django_ag_ui.agent.with_logged_steps import with_logged_steps
from django_ag_ui.agent.with_new_turn import with_new_turn
from django_ag_ui.agent.with_own_answers import with_own_answers
from django_ag_ui.agent.with_prompts_ahead import with_prompts_ahead
from django_ag_ui.agent.with_sent_prompts import with_sent_prompts
from django_ag_ui.agent.with_settled_notes import with_settled_notes
from django_ag_ui.agent.with_stored_activities import with_stored_activities
from django_ag_ui.agent.with_stored_joins import with_stored_joins
from django_ag_ui.agent.with_stored_turns import with_stored_turns
from django_ag_ui.agent.with_unsaved_notes import with_unsaved_notes
from django_ag_ui.agent.with_unsaved_prompts import with_unsaved_prompts
from django_ag_ui.agent.without_dropped_results import without_dropped_results
from django_ag_ui.agent.without_file_activities import without_file_activities
from django_ag_ui.agent.without_kept_copies import without_kept_copies
from django_ag_ui.agent.without_subagent_messages import without_subagent_messages
from django_ag_ui.agent.without_tool_messages import without_tool_messages
from django_ag_ui.agent.without_unread_turns import without_unread_turns
from django_ag_ui.agent.work_item_thread_error import WorkItemThreadError
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.constants import CLIENT_FILES_KEY, CLIENT_METADATA_KEY
from django_ag_ui.mentions.posted_mentions import posted_mentions
from django_ag_ui.mentions.resolve_from_source import resolve_from_source
from django_ag_ui.mentions.resolve_mentions import resolve_mentions
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.persistence.split_guides_offered import split_guides_offered
from django_ag_ui.persistence.split_saved_run import split_saved_run
from django_ag_ui.persistence.utils import messages_to_jsonable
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
    ``unsaved_runs`` are the runs in it that ``source_messages`` lacks: a prompt of theirs
    that a compaction dropped is stored in its place, and the model is not sent it. One that
    ``source_messages`` holds was edited: it replaces the stored one and what followed that.

    The session trusts ``run_input``. A caller that fills it from a client's post must
    first take out its ``pydantic_ai_file`` and ``pydantic_ai_uploaded_file``
    activities, as ``DjangoAGUIView`` does, or the client can give the model a file.

    Outside a resume, ``stored_messages`` is the thread's stored conversation: the
    save keeps each activity in it that the client left out of the messages it
    posted, as far as the posted turns agree with the stored ones.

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
        unsaved_runs: Sequence[UnsavedRun] = (),
        stored_messages: list[Message] | None = None,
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
        self._thread: ContinuedThread | None = None
        if self._step_persistence() is not None:
            self._capabilities.append(MarkEnqueued(message_history or ()))
            _, self._sent = continued_history(message_history or [], run_input.messages)
            results = any(isinstance(message, ToolMessage) for message in self._sent)
            approvals = bool(run_input.resume) or deferred_tool_results is not None
            self._answers = results or approvals
            self._thread = continued_thread(
                message_history, run_input.messages, self._sent, answers=self._answers
            )
            listed = [*self._thread.before, *self._thread.sent] if self._thread else None
            self._capabilities.append(MarkClientPrompts(listed))
        self._park = park
        self._waiting: tuple[RunWaiting, ...] = ()
        self._deps = deps
        self._audit_logger = audit_logger
        self._config = config
        self._conversation_store = conversation_store
        self._persist_partial = persist_partial
        self._mentions = tuple(m for m in mentions if not isinstance(m, AgentMentionSource))
        self._agents = tuple(m for m in mentions if isinstance(m, AgentMentionSource))
        self._act = act
        asked_for, stored = message_history, source_messages
        self._stored = {message.id for message in source_messages or ()}
        settled = next((run for run in unsaved_runs if isinstance(run, SettledRun)), None)
        self._is_settled = settled is not None
        self._resumed = message_history or []
        self._killed = unsaved_runs
        if settled is not None and settled.logged is not None:
            source_messages = self._settled(settled.logged, source_messages or [])
            asked = tuple(m for m in source_messages if isinstance(m, UserMessage))
            self._killed = unsaved_runs = [replace(settled, prompts=asked)]
        elif settled is not None:
            row = source_messages or []
            lost = self._lost_calls(row)
            self._resumed = with_logged_steps(self._resumed, row, last=lost, run_id=settled.run_id)
            self._killed = ()
        if message_history is not None:
            message_history = with_prompts_ahead(message_history, run_input.messages)
        self._message_history = message_history
        self._source_messages = source_messages
        saved = [run for run in unsaved_runs if isinstance(run, SavedRun)]
        self._saved_prompts = {prompt.id for run in saved for prompt in run.prompts}
        self._posts = tuple(run for run in unsaved_runs if run not in saved)
        history = message_history or []
        if settled is not None:
            history = with_prompts_ahead(self._resumed, run_input.messages)
        cut = self._replay(history, self._posts)
        if (turn := self._edit_not_held()) is not None:
            cut = self._replay(history, (*self._posts, turn))
        noted = [run for run in unsaved_runs if isinstance(run, NotedRun)]
        self._noted = [run for run in noted if run.run_id not in cut]
        self._stored_messages = stored_messages or []
        self._deferred_tool_results = deferred_tool_results
        self._prior: list[Message] | None = None
        self._refusal = compacted_away_turn(
            asked_for,
            stored,
            run_input.messages,
            preserve_file_data=config.preserve_file_data,
        )
        self._timeout = timeout if timeout is not None else config.run_timeout_seconds
        self._token = CancellationToken()
        self._ended: RunOutcome | None = None
        self._audited = False
        self._forward_reasoning = config.forward_reasoning
        self._adapter = _ClientFilesAdapter(
            agent,
            run_input,
            manage_system_prompt=cast("Any", config.manage_system_prompt),
            manage_message_history="client" if message_history is None else "server",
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
                self._prior = with_stored_activities(self._posted, self._stored_messages)
            elif self._is_settled and (parted := self._parted_by_an_unread_prompt()):
                kept, turn = parted
                self._prior = [*kept, *(without_answered_by(message) for message in turn)]
            else:
                files = self._config.preserve_file_data
                whole = self._with_own_ids(self._kept_history)
                posted = self._run_input.messages
                read, _ = continued_history(self._message_history, posted, preserve_file_data=files)
                history, new_turn = continued_history(whole, posted, preserve_file_data=files)
                if edited := self._edited_ahead(history, new_turn):
                    posted = edited
                    history, _ = continued_history(whole, posted, preserve_file_data=files)
                again = _prompts_run_past(self._dumped(history)[0], new_turn)
                new_turn = [message for message in new_turn if message.id not in again]
                self._row = self._to_changed_files(read, again.values())
                self._row = _to_a_later_prompt(self._row, new_turn, self._dumped(whole)[0])
                if self._cut or _is_compacted(whole):
                    resubmitted = {message.id for message in new_turn}
                    whole = with_unsaved_prompts(whole, self._unsaved_runs, resubmitted=resubmitted)
                    history, _ = continued_history(whole, posted, preserve_file_data=files)
                if self._noted:
                    whole = with_unsaved_notes(whole, self._noted, self._row)
                    history, _ = continued_history(whole, posted, preserve_file_data=files)
                noted = self._noted, self._row
                kept = with_logged_notes(self._with_stored(whole, history, new_turn), *noted)
                pending = {call.tool_call_id for call in pending_tool_calls(history)}
                row = _uncalled(self._row)
                saved = without_dropped_results(new_turn, pending=pending, kept=kept, row=row)
                if len(saved) < len(new_turn):
                    new_turn = saved
                    kept = with_logged_notes(self._with_stored(whole, history, saved), *noted)
                kept = [_as_sent_again(message, again.get(message.id)) for message in kept]
                kept = with_sent_prompts(kept, posted={message.id for message in new_turn})
                if self._thread is not None and not self._answers:
                    kept, new_turn = self._as_listed(self._thread, kept, new_turn)
                if self._is_settled:
                    kept = with_settled_notes(kept, self._source_messages or [])
                self._prior = [*kept, *(without_answered_by(message) for message in new_turn)]
            if self._is_settled:
                self._prior = [m for m in self._prior if not _is_empty(m)]
        return self._prior

    def _parted_by_an_unread_prompt(self) -> tuple[list[Message], list[Message]] | None:
        _, turn = continued_history([], self._run_input.messages)
        thread = self._source_messages or []
        kept, added = with_new_turn(
            thread,
            turn,
            waiting={call.tool_call_id for call in pending_tool_calls(self._resumed)},
            resumes=bool(self._run_input.resume) or self._deferred_tool_results is not None,
        )
        copies = _every_copy(self._dumped(self._resumed)[0])
        named = {message.id for message, posted in copies if posted}
        held = {message.id for message in thread if isinstance(message, UserMessage)} - named
        if held.isdisjoint(message.id for message in turn):
            return None
        first = next((m for m in added if isinstance(m, UserMessage) and m.id in held), None)
        # One that no row holds is asked anew, after what the model still reads of the runs since.
        if first and first.id not in self._stored and not _is_edit(first, _said_texts(thread)):
            kept += _read_since(first.id, thread, [message for message, _ in copies])
        return kept, added

    def _lost_calls(self, row: Sequence[Message]) -> list[Message]:
        """The calls this run answers that the history lost to a killed run's answer."""
        posted = {m.tool_call_id for m in self._run_input.messages if isinstance(m, ToolMessage)}
        held = {message_key(message) for message, _ in _every_copy(self._dumped(self._resumed)[0])}
        calls = [m for m in row if isinstance(m, AssistantMessage) and m.tool_calls]
        asked = [m for m in calls if posted.intersection(call.id for call in m.tool_calls or ())]
        return [message for message in asked if message_key(message) not in held]

    def _settled(self, logged: LoggedThread, row: Sequence[Message]) -> list[Message]:
        named = accumulate((m.run_id for m in self._resumed), lambda last, now: now or last)
        whole = [replace(m, run_id=by) for m, by in zip(self._resumed, named, strict=True)]
        run = [message for message in whole if message.run_id == logged.run_id]
        made = _every_copy(self._dumped(run)[0])
        # Its first request can also deliver what the tools of the run before it enqueued.
        answers = (at for at, (m, _) in enumerate(made) if isinstance(m, _ANSWERS))
        at = next(answers, len(made))
        waiting = {call.tool_call_id for call in pending_tool_calls(self._resumed)}
        posted = self._run_input.messages
        waiting |= {m.tool_call_id for m in posted if isinstance(m, ToolMessage)}
        thread, lacked = settled_thread(
            logged,
            row,
            told=[message for message, _ in _every_copy(self._dumped(self._resumed)[0])],
            made=[m for m, sent in made[at:] if not sent and m.id not in logged.turn],
            waiting=waiting,
            asked={prompt.id for prompt in thread_prompts_of(self._resumed) or ()},
            posted=[*posted, *(m for m, _ in _every_copy(self._dumped(logged.earlier)[0]))],
        )
        self._resumed = with_logged_steps(whole, thread, last=lacked, run_id=logged.run_id)
        return thread

    def _as_listed(
        self, thread: ContinuedThread, kept: list[Message], new_turn: list[Message]
    ) -> tuple[list[Message], list[Message]]:
        before = {prompt.id for prompt in thread.before}
        sent = {prompt.id for prompt in thread.sent} | {m.id for m in new_turn} - before
        new_turn = [message for message in self._sent if message.id in sent]
        dumped = self._dumped(self._resumed)[0]
        every = _every_copy(dumped)
        asked = [message for run in self._killed for message in run.prompts]
        resumed = thread.resumed
        theirs = {prompt.id for prompt in resumed}
        told = [(message.id, str(message.content)) for message, posted in every if posted]
        marked = {name for name, _ in told}
        row = self._source_messages or []
        answered = _is_answered(self._resumed)
        copies = [*(m for m, _ in every), *row, *asked, *self._run_input.messages]
        if answered and self._killed:
            replaced = {p.id for p in thread.before for m in copies if _is_told(p, m)}
            whole = not _is_compacted(self._resumed)
            kept = without_unread_turns(kept, thread.before, every, replaced=replaced, whole=whole)
        named = theirs | sent
        held = [m for m in kept if isinstance(m, UserMessage) and m.id in named]
        as_listed = [ThreadPrompt.of(m) for m in held] == [p.in_turn(0) for p in thread.before]
        whole = not _is_compacted(self._resumed)
        known = named | {message.id for message in row}
        as_listed &= all(m.id in known for m in kept if isinstance(m, UserMessage))
        as_listed &= is_unbranched(row, resumed, dumped, whole=whole)
        as_listed &= len(told) == len(set(told))
        if as_listed and (
            not whole or is_unbranched(kept, resumed, dumped, whole=True, ended=True)
        ):
            if whole or not before:
                return kept, new_turn
            return with_own_answers(kept, thread.before, resumed, self._row), new_turn
        copies = [*kept, *copies]
        # A host can fold turns away and leave no mark: then a prompt of the thread is missing.
        if _is_compacted(self._resumed) or not theirs <= marked:
            if not before:
                return [], new_turn
            cut = sent | theirs - before
            listed = with_listed_prompts(kept, thread.before, copies, cut=cut, whole=False)
            return with_own_answers(listed, thread.before, resumed, row), new_turn
        unsaved = {message.id for message in asked}
        if not answered and keeps_turns_stored_since(row, resumed, before, self._killed):
            cut = sent | unsaved - before
            listed = with_listed_prompts(kept, thread.before, copies, cut=cut, whole=False)
            return listed, new_turn
        cut = sent | marked - before
        ran_here = {message.run_id for message in self._resumed}
        runs = [run for run in self._noted if run.run_id in ran_here]
        noted = with_unsaved_notes(self._resumed, runs, self._row)
        posted = [message for message, _ in _every_copy(self._dumped(noted)[0])]
        listed = with_listed_prompts(posted, thread.before, copies, cut=cut, whole=True)
        listed = with_logged_notes(listed, self._noted, self._row)
        marks = [(message, SentPrompt.of(message)) for message in dumped]
        added = {str(message.content) for message, mark in marks if mark and mark.prompt is None}
        listed = with_stored_turns(listed, [self._row, kept], before, added=added)
        return listed, new_turn

    def _with_stored(
        self, whole: list[ModelMessage], history: list[ModelMessage], new_turn: list[Message]
    ) -> list[Message]:
        """``history``, the part kept of the ``whole`` one, with what its thread's row holds."""
        kept, prompts = self._dumped(history)
        row = self._row
        if not row and not self._unsaved_runs:
            return kept
        said = without_tool_messages(row)
        kept = lend_answered_by(kept, row)
        named = {name for message in history if (name := get_ui_message_id(message))}
        named |= {
            m.id for m in kept if (mark := SentPrompt.of(m)) and mark.prompt and mark.prompt.id
        }
        unsaved: list[Message] | None = None
        since = unsaved_since(whole, row, unsaved=self._unsaved_ids(), cut=self._cut)
        if since is None and self._shorter:
            since = len(history)
        if since is None and _is_compacted(history):
            earlier, run = self._parted(kept, history, _last_run(history))
            run = with_stored_joins(run, said)
            posted = self._saved_prompts
            kept, unsaved = proven_run(run, said, earlier=earlier, prompts=prompts, posted=posted)
        else:
            if since is not None:
                kept, unsaved = self._parted(kept, history, since)
            reserved = {message.id for message in new_turn}
            kept = with_stored_joins(kept, said)
            by_id = since is not None
            kept = lend_stored_ids(kept, said, reserved=reserved, named=named, prompts_by_id=by_id)
        turn = self._run_input.model_copy(update={"messages": new_turn})
        asked = self._asked_prompts()
        lost = {name: prompt for name, prompt in asked.items() if name not in named}
        transcript = full_transcript(
            kept,
            row,
            resubmitted={message.id for message in new_turn},
            unsaved=unsaved,
            named=named,
            answered=answered_calls(turn),
            prompts=prompts,
            lost=lost.values(),
        )
        return [lost.get(m.id) or _as_asked(m, asked.get(m.id)) for m in transcript]

    def _replay(self, history: list[ModelMessage], runs: Sequence[UnsavedRun]) -> set[str]:
        """Set what this run goes on from, and return which ``runs`` it cuts."""
        replayed = _replayed(self._source_messages or [], runs, history)
        self._row, self._unsaved_runs, self._kept_history, cut = replayed
        left = {message.run_id for message in self._kept_history}
        self._shorter = len(self._kept_history) < len(history)
        self._cut = self._shorter or not left.issuperset(self._unsaved_ids())
        return cut

    def _edit_not_held(self) -> UnsavedRun | None:
        """This run, where it edits a prompt that the history does not name, so cannot cut at."""
        if not self._posts:
            return None
        _, new_turn = continued_history([], self._run_input.messages)
        prompts = tuple(m for m in new_turn if isinstance(m, UserMessage))
        asked = [prompt for run in self._posts for prompt in run.prompts]
        said = _said_texts([*(self._source_messages or []), *asked])
        named = {get_ui_message_id(m) for m in self._with_own_ids(self._kept_history)}
        if not any(_is_edit(prompt, said) and prompt.id not in named for prompt in prompts):
            return None
        return UnsavedRun(self._run_input.run_id, prompts)

    def _to_changed_files(
        self, read: list[ModelMessage], posted: Iterable[Message]
    ) -> list[Message]:
        """The row up to a prompt the model reads with other files; a settled row has no branch."""
        if self._is_settled:
            return self._row
        return to_changed_files(
            self._row,
            read,
            posted=posted,
            sent=lambda message: (message.metadata or {}).get(_CLIENT_FILES) or (),
            dump=lambda messages: self._dumped(messages)[0],
        )

    def _edited_ahead(
        self, history: list[ModelMessage], new_turn: list[Message]
    ) -> list[UserMessage]:
        """The first prompt of the thread ``new_turn`` edits, unless the run answers a call."""
        if pending_tool_calls(history):
            return []
        said = _said_texts([*self._dumped(history)[0], *self._row])
        edited = {m.id: m for m in new_turn if isinstance(m, UserMessage) and _is_edit(m, said)}
        return [edited[name] for name in said if name in edited][:1]

    def _unsaved_ids(self) -> set[str]:
        return {run.run_id for run in self._posts}

    def _asked_prompts(self) -> dict[str, UserMessage]:
        """The prompts of unsaved runs that the thread lacks, by id."""
        return {prompt.id: prompt for run in self._unsaved_runs for prompt in run.prompts}

    def _with_own_ids(self, history: Sequence[ModelMessage]) -> list[ModelMessage]:
        """``history``, each prompt of an unsaved run apart from what it was joined to."""
        posted = [prompt for run in self._posts for prompt in run.prompts]
        ids = {prompt.id for prompt in posted}
        said = _said_texts(self._source_messages or [])
        replaced = {said[prompt.id] for prompt in posted if _is_edit(prompt, said)}
        row = {message.id for message in self._row}
        added = {run.run_id: row.union(p.id for p in run.prompts) for run in self._unsaved_runs}
        named = {name for message in history if (name := get_ui_message_id(message))}
        whole_row = self._cut or _is_compacted(history)
        results = {m.tool_call_id for m in self._row if isinstance(m, ToolMessage)}
        out: list[ModelMessage] = []
        for message in history:
            post = get_ui_message_id(message)
            if post in ids or post and message.run_id in added:
                own = added.get(message.run_id or "", ids) - named
                notes = _notes_after(results, message)
                split = _apart(message, posted, own, replaced, notes=notes, alone=whole_row)
                named |= {name for one in split if (name := get_ui_message_id(one))}
                out += split
            else:
                out.append(message)
        return out

    def _parted(
        self, dumped: list[Message], history: list[ModelMessage], at: int
    ) -> tuple[list[Message], list[Message]]:
        """``dumped`` up to the message ``at`` of the ``history`` it was dumped from, and after."""
        known = len(self._dumped(history[:at])[0])
        return dumped[:known], dumped[known:]

    def _dumped(
        self, history: Sequence[ModelMessage]
    ) -> tuple[list[Message], dict[str, SaidPrompt]]:
        """``history`` as the row may hold it, and what each of its prompts says in full."""
        shown = self._for_client(_without_compactions(history))
        files = self._config.preserve_file_data
        dumped = EnqueuedDumpAdapter.dump_messages(shown, preserve_file_data=files)
        named = under_sent_ids(dumped)
        return _without_server_files(shown, named), history_prompts(shown, named)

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

        return _on_complete

    async def _snapshot_open_end(self, messages: list[ModelMessage]) -> None:
        """Save a history ending on open calls as interrupted, which ``StepPersistence`` skips."""
        persistence = self._step_persistence()
        if persistence is None or persistence.run_id is None:
            return
        from pydantic_ai_harness.step_persistence import ContinuableSnapshot  # noqa: PLC0415 - optional dependency

        await persistence.store.save_snapshot(
            ContinuableSnapshot(
                run_id=persistence.run_id,
                step_index=sum(isinstance(m, ModelResponse) for m in messages),
                messages=mark_waiting(messages, self._waiting),
                conversation_id=self._run_input.thread_id,
                parent_run_id=persistence.parent_run_id,
                agent_name=persistence.agent_name,
                state="interrupted",
            )
        )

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

    def _owner_id(self) -> str | None:
        """The owner scope stamped onto the stored conversation."""
        owner_id = owner_id_for(self._request)
        if owner_id is not None:
            return owner_id
        session = getattr(self._request, "session", None)
        if getattr(session, "session_key", None) is None:
            return None
        return resolve_owner_id(self._request, allow_anonymous=True)

    def _message_saver(self) -> Callable[[list[Message]], Awaitable[None]] | None:
        """A closure persisting AG-UI messages to the configured store."""
        store: ConversationStore = self._conversation_store
        if not self._persists():
            return None
        thread_id: str = self._run_input.thread_id
        run_id: str = self._run_input.run_id
        owner_id = self._owner_id()
        request = self._request

        async def _save(messages: list[Message]) -> None:
            if not self._config.store_file_data:
                messages = without_file_activities(messages, (FILE_ACTIVITY_TYPE,))
            conversation = Conversation(
                # The AG-UI wire shape is serialised here, not in the substrate.
                thread_id=thread_id,
                messages=messages_to_jsonable(with_saved_run(messages, run_id)),
                owner_id=owner_id,
            )
            try:
                await store.save(conversation, request=request)
            except AnonymousOperationError:
                return

        return _save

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
                        partial = transcript.messages()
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
_ANSWERS = (AssistantMessage, ReasoningMessage)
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


def _prompts_run_past(
    kept: Sequence[Message], new_turn: Sequence[Message]
) -> dict[str, UserMessage]:
    """The prompts of ``new_turn`` in the history the run kept, by id: it goes on after them."""
    held = {message.id for message in kept if isinstance(message, UserMessage)}
    return {m.id: m for m in new_turn if isinstance(m, UserMessage) and m.id in held}


def _to_a_later_prompt(
    row: Sequence[Message], new_turn: Sequence[Message], known: Sequence[Message]
) -> list[Message]:
    """``row`` up to a prompt of ``new_turn`` that the history, ``known`` in full, never held."""
    held = {message.id for message in known}
    later = {m.id for m in new_turn if isinstance(m, UserMessage) and m.id not in held}
    return list(takewhile(lambda message: message.id not in later, row))


def _as_posted(stored: Message, posted: UserMessage | None) -> Message:
    """``stored``, or the prompt ``posted`` under its id where that one's text was edited."""
    if posted is None or said_prompts(posted)[0].text == said_prompts(stored)[0].text:
        return stored
    return posted


def _as_sent_again(stored: Message, posted: UserMessage | None) -> Message:
    """``stored``, or the prompt ``posted`` under its id where that says or shows another thing."""
    if posted is None or not isinstance(stored, UserMessage):
        return stored
    return stored if all(ThreadPrompt.of(posted).likeness(stored)) else posted


def _as_asked(stored: Message, asked: UserMessage | None) -> Message:
    """``_as_posted``, with its metadata: what stands in for a lost prompt has none."""
    if asked is not None and stored.metadata is None:
        stored = stored.model_copy(update={"metadata": asked.metadata})
    return _as_posted(stored, asked)


def _said_texts(messages: Iterable[Message]) -> dict[str, str]:
    return {m.id: said_prompts(m)[0].text for m in messages if isinstance(m, UserMessage)}


def _read_since(prompt: str, thread: Sequence[Message], read: Sequence[Message]) -> list[Message]:
    """The answer to ``prompt`` if the model ``read`` a step of it, and the turns since it read."""
    keys = {message_key(message) for message in read}
    since = [*dropwhile(lambda message: message.id != prompt, thread)][1:]
    own = takewhile(lambda message: not isinstance(message, UserMessage), since)
    is_read = any(message_key(message) in keys for message in own)
    kept: list[Message] = []
    for message in since:
        if isinstance(message, UserMessage):
            is_read = message_key(message) in keys
        if is_read:
            kept.append(message)
    return kept


def _is_empty(message: Message) -> bool:
    """Whether ``message`` is a prompt that was only files, none of which any store holds."""
    return isinstance(message, UserMessage) and not message.content


def _is_edit(prompt: UserMessage, said: Mapping[str, str]) -> bool:
    """Whether the thread, whose prompts read as ``said`` by id, holds ``prompt`` otherwise."""
    text = said_prompts(prompt)[0].text
    return said.get(prompt.id, text) != text


def _replayed(
    row: list[Message], runs: Sequence[UnsavedRun], history: list[ModelMessage]
) -> tuple[list[Message], tuple[UnsavedRun, ...], list[ModelMessage], set[str]]:
    """``row``, what ``runs`` add, ``history`` and the runs cut at a prompt a later one sent."""
    left = {message.run_id for message in history if message.run_id}
    answering = _answering(runs, row, history)
    latest = {prompt.id: prompt for run in runs for prompt in run.prompts}
    held: dict[str, str | None] = {message.id: None for message in row}
    said = _said_texts(row)
    last = takewhile(lambda message: isinstance(message, UserMessage), reversed(row))
    unanswered = {message.id: message for message in last if isinstance(message, UserMessage)}
    order = [run.run_id for run in runs]
    before = takewhile(lambda message: message.run_id not in order, history)
    branched = {get_ui_message_id(message) for message in before}
    cuts_any = _is_compacted(history)
    dropped: set[str] = set()
    edge: str | None = None
    for at, run in enumerate(runs):
        asked = () if run.run_id in answering else run.prompts
        edited = {prompt.id for prompt in asked if _is_edit(prompt, said)}
        if (first := next((name for name in held if name in edited), None)) is not None:
            by = held[first]
            stored = unanswered.get(first)
            joined = stored is not None and is_joined(stored, history, runs[:at])
            earlier_never_had_it = not (by or cuts_any or first in branched or joined)
            if not earlier_never_had_it:
                dropped.update(order[order.index(by) if by else 0 : order.index(run.run_id)])
            edge = edge if by else first
            after = list(held)[list(held).index(first) :]
            spared = left if earlier_never_had_it else ()
            held = {name: at for name, at in held.items() if name not in after or at in spared}
        for name in [prompt.id for prompt in asked[-1:] if prompt.id in held]:
            after = list(held)[list(held).index(name) :]
            if held[name] is None or not any(held[later] in left for later in after):
                begun = order.index(by) if (by := held[name]) else 0
                dropped.update(set(order[begun : order.index(run.run_id)]) - left)
                held = {kept: by for kept, by in held.items() if kept not in after}
        posted = {prompt.id for prompt in run.prompts}
        for name in posted & unanswered.keys():
            if held.get(name, "") is None:
                del held[name]
        for prompt in run.prompts:
            held.setdefault(prompt.id, run.run_id)
        said.update(_said_texts(run.prompts))
    kept = [*takewhile(lambda m: not isinstance(m, UserMessage) or held.get(m.id, "") is None, row)]
    added = tuple(
        UnsavedRun(run.run_id, tuple(latest[name] for name in held if held[name] == run.run_id))
        for run in runs
    )
    told = [_as_posted(message, latest.get(message.id)) for message in kept]
    history = _less_runs(history, dropped)
    kept_history = _less_cut(history, kept, edge, order) if runs else history
    return told, added, kept_history, dropped


def _answering(
    runs: Sequence[UnsavedRun], row: Sequence[Message], history: Sequence[ModelMessage]
) -> set[str]:
    """Which ``runs`` answered an open call, and were not just sent what a failed run left."""
    posts = {m.run_id: m for m in history if m.run_id and get_ui_message_id(m)}
    told = {message.tool_call_id for message in row if isinstance(message, ToolMessage)}
    found = {
        run_id
        for run_id, post in posts.items()
        if any(isinstance(p, ToolReturnPart) and p.tool_call_id not in told for p in post.parts)
    }
    if runs and runs[0].run_id not in posts and _open_calls(row):
        found.add(runs[0].run_id)
    return found & {run.run_id for run in runs if run.answers}


def _open_calls(row: Sequence[Message]) -> set[str]:
    calls = [m.tool_calls or () for m in row if isinstance(m, AssistantMessage)]
    answered = {m.tool_call_id for m in row if isinstance(m, ToolMessage)}
    return {call.id for made in calls for call in made} - answered


def _less_runs(history: list[ModelMessage], dropped: Collection[str]) -> list[ModelMessage]:
    """A compaction can put the result of a kept call in the first request of a dropped run."""
    kept: list[ModelMessage] = []
    called: set[str] = set()
    for message in history:
        if message.run_id not in dropped:
            called |= {part.tool_call_id for part in message.parts if part.part_kind == "tool-call"}
            kept.append(message)
        elif parts := [p for p in message.parts if getattr(p, "tool_call_id", None) in called]:
            kept.append(ModelRequest(parts=cast("Any", parts)))
    return kept


def _less_cut(
    history: list[ModelMessage],
    row: Sequence[Message],
    edge: str | None,
    unsaved: Collection[str],
) -> list[ModelMessage]:
    said = _said_texts(row)
    cut = _is_compacted(history)
    kept: list[ModelMessage] = []
    run_id: str | None = None
    for message in history:
        name = get_ui_message_id(message)
        run_id = message.run_id or run_id
        fed_back = any(part.part_kind in _FED_BACK for part in message.parts)
        if run_id in unsaved and (message.run_id or fed_back):
            kept.append(message)
            continue
        edited = name in said and _reads_otherwise(message, said[name])
        if name and (name == edge or edited):
            cut = True
        if not cut:
            kept.append(message)
        elif name in said:
            parts = [part for part in message.parts if part.part_kind not in _FED_BACK]
            kept.append(replace(message, parts=parts))
    called = {
        call.id for m in row if isinstance(m, AssistantMessage) for call in m.tool_calls or ()
    }
    called |= {p.tool_call_id for m in kept for p in m.parts if p.part_kind == "tool-call"}
    whole = [
        [p for p in m.parts if p.part_kind != "tool-return" or p.tool_call_id in called]
        for m in kept
    ]
    return [
        message if len(parts) == len(message.parts) else replace(message, parts=parts)
        for message, parts in zip(kept, whole, strict=True)
        if parts
    ]


def _reads_otherwise(message: ModelMessage, text: str) -> bool:
    dumped = OutcomeAGUIAdapter.dump_messages([message])
    return said_prompts(dumped[-1])[0].text != text


def _apart(
    message: ModelMessage,
    posted: Sequence[UserMessage],
    own: set[str],
    replaced: set[str],
    *,
    notes: list[Any],
    alone: bool,
) -> list[ModelMessage]:
    """``message`` split after its ``own`` prompts, less those of others or ``replaced``."""
    left = set(own)
    marks = {key: mark for key, mark in (message.metadata or {}).items() if key != _CLIENT_METADATA}
    out: list[ModelMessage] = []
    parts: list[Any] = []
    recorded = ClientPrompt.KEY in marks
    sent = {id(part): held.id for part, held in client_prompts_of(message) if held and recorded}
    for part in message.parts[:-1]:
        parts.append(part)
        if not isinstance(part, UserPromptPart) or part in notes:
            continue
        dumped = OutcomeAGUIAdapter.dump_messages([ModelRequest(parts=[part])])
        texts = [said_prompts(one)[0].text for one in dumped]
        alike = [prompt.id for prompt in posted if said_prompts(prompt)[0].text in texts]
        name = next((name for name in alike if name in left), None)
        if name is not None:
            left.remove(name)
            split = replace(message, parts=parts, metadata=marks)
            set_ui_message_id(split, name)
            out.append(split)
            parts = []
        elif (alike or alone or not replaced.isdisjoint(texts)) and (
            sent.get(id(part), "") != get_ui_message_id(message)
        ):
            parts.pop()
    return [*out, replace(message, parts=[*parts, message.parts[-1]])]


def _notes_after(results: Collection[str], message: ModelMessage) -> list[Any]:
    """What tools enqueued in ``message``, where it also holds one of the ``results``."""
    if not any(getattr(part, "tool_call_id", None) in results for part in message.parts):
        return []
    named = [parts for name, parts in enqueued_parts(message) if name is not None]
    return [part for parts in named for part in parts]


def _uncalled(row: Sequence[Message]) -> list[Message]:
    """``row`` less the results whose calls it holds, which it keeps or drops with their calls."""
    calls = [m.tool_calls or () for m in row if isinstance(m, AssistantMessage)]
    called = {call.id for made in calls for call in made}
    return [m for m in row if not isinstance(m, ToolMessage) or m.tool_call_id not in called]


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


def _is_answered(history: Sequence[ModelMessage]) -> bool:
    """Whether the model replied in the last run; its last results, if killed there, name no run."""
    if any(isinstance(message, ModelResponse) for message in history[_last_run(history) :]):
        return True
    return ClientPrompt.KEY not in (history[-1].metadata or {})


def _is_told(prompt: ThreadPrompt, message: Message) -> bool:
    if not isinstance(message, UserMessage) or message.id != prompt.id:
        return False
    return all(prompt.likeness(message))


def _last_run(history: Sequence[ModelMessage]) -> int:
    """Where the messages of the last run of ``history`` begin."""
    run_id = history[-1].run_id
    return next(at for at in range(len(history)) if all(m.run_id == run_id for m in history[at:]))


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


def _without_server_files(
    history: Sequence[ModelMessage], dumped: Sequence[Message]
) -> list[Message]:
    """``history`` as ``dumped``, its prompts keeping only the inline files the client sent."""
    marks: dict[str | None, dict[str, Any]] = {}
    for message in history:
        held = {key: value for key, value in (message.metadata or {}).items() if value}
        marks.setdefault(get_ui_message_id(message), {}).update(held)
    kept: list[Message] = []
    for message in dumped:
        held = marks.get(message.id, {})
        files, metadata = held.get(_CLIENT_FILES), held.get(_CLIENT_METADATA)
        if mark := SentPrompt.of(message):
            files = mark.prompt.files if mark.prompt else None
            metadata = mark.prompt.metadata if mark.prompt else None
        if files and isinstance(message.content, list):
            left: Counter[str | None] = Counter(files)
            parts = []
            for part in message.content:
                digest = file_digest(part)
                if digest is None or left[digest]:
                    left[digest] -= 1
                    parts.append(part)
            shown = [message.model_copy(update={"content": parts})] if parts else []
        else:
            shown = strip_binary_content([message])
        if metadata:
            shown = [
                one.model_copy(update={"metadata": {**metadata, **(one.metadata or {})}})
                for one in shown
            ]
        kept += shown
    return kept


def _every_copy(dumped: Sequence[Message]) -> list[tuple[Message, bool]]:
    """Each message of ``dumped``, a prompt under the id it was posted by, and if a client did."""
    out: list[tuple[Message, bool]] = []
    for message in dumped:
        mark = SentPrompt.of(message)
        if mark is None:
            out.append((message, False))
        elif mark.prompt is not None:
            held = {k: v for k, v in (message.metadata or {}).items() if k != SentPrompt.KEY}
            update = {"id": mark.prompt.id or message.id, "metadata": held or None}
            out.append((message.model_copy(update=update), bool(mark.prompt.id)))
    return out


__all__ = ["AgentSession"]
