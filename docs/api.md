# API reference

Autodoc of the public surface re-exported from `django_ag_ui`. Everything below
is importable directly, e.g. `from django_ag_ui import ToolRegistry`.

## Registry

::: django_ag_ui.ToolRegistry

::: django_ag_ui.tool

::: django_ag_ui.build_input_schema

::: django_ag_ui.ToolSpec

::: django_ag_ui.ToolBinding

::: django_ag_ui.ToolCategory

::: django_ag_ui.X_DESTRUCTIVE_KEY

::: django_ag_ui.X_CATEGORY_KEY

::: django_ag_ui.X_CONFIRM_KEY

::: django_ag_ui.X_SUMMARY_KEY

## Skills

::: django_ag_ui.SkillRegistry

::: django_ag_ui.SkillSpec

::: django_ag_ui.skills.skills_view.SkillsView

::: django_ag_ui.skills.skill_editor_view.SkillEditorView

::: django_ag_ui.routines.routine_editor_view.RoutineEditorView

::: django_ag_ui.SKILLS_CHANGED_EVENT_NAME

::: django_ag_ui.skills.announce_skill_changed

::: django_ag_ui.GUIDES_OFFERED_EVENT_NAME

::: django_ag_ui.guides_offered

## Connectors

::: django_ag_ui.connectors.ConnectorMount

::: django_ag_ui.connectors.ConnectorEditorView

::: django_ag_ui.connectors.ConnectorListView

::: django_ag_ui.connectors.ConnectorAuthorizationView

::: django_ag_ui.connectors.CONNECTOR_FIELD

::: django_ag_ui.connectors.CONNECTOR_AUTHORIZED_MESSAGE

::: django_ag_ui.connectors.CONNECTORS_CHANGED_EVENT_NAME

::: django_ag_ui.connectors.connectors_changed

::: django_ag_ui.connectors.announce_connector_changed

::: django_ag_ui.connectors.CONNECTORS_NEED_CONNECT_EVENT_NAME

::: django_ag_ui.connectors.connectors_need_connect

## Saved widgets

::: django_ag_ui.widgets.WidgetMount

::: django_ag_ui.widgets.WidgetsView

## Mentions

::: django_ag_ui.MentionSource

::: django_ag_ui.MentionMatch

::: django_ag_ui.MentionRef

::: django_ag_ui.agent_mention_source

::: django_ag_ui.AgentMentionSource

::: django_ag_ui.mentions.MentionsView

## Named agents

::: django_ag_ui.agent.named_agents.named_agent_editor_view.NamedAgentEditorView

## Answers

::: django_ag_ui.AnswersServer

::: django_ag_ui.AnswerSkill

::: django_ag_ui.AnswerSubject

::: django_ag_ui.BeforeRun

## Agent and view

::: django_ag_ui.AGUIServer

::: django_ag_ui.AgentsDirectory

::: django_ag_ui.DjangoAGUIView

::: django_ag_ui.BeforeChatRun

::: django_ag_ui.AgentSession

::: django_ag_ui.ParkRun

::: django_ag_ui.agent.headless_runner.AGUIHeadlessRunner

::: django_ag_ui.agent.queued_start.start_from_sync

::: django_ag_ui.agent.thread_busy_error.ThreadBusyError

::: django_ag_ui.agent.headless_throttled_error.HeadlessThrottledError

::: django_ag_ui.agent.partial_answer_error.PartialAnswerError

::: django_ag_ui.WorkItemThreadError

::: django_ag_ui.agent.claim_lapsed_error.ClaimLapsedError

::: django_ag_ui.constants.RUN_LEASE

::: django_ag_ui.constants.CONTRACT_VERSION

::: django_ag_ui.constants.QUEUED_RUN_LEASE

::: django_ag_ui.constants.RUN_HEADLESS_SPEC

::: django_ag_ui.constants.ENQUEUED_MESSAGES_ACTIVITY_TYPE

::: django_ag_ui.constants.NAMED_BY_SERVER_FIELD

::: django_ag_ui.constants.SENT_BY_TOOL_FIELD

::: django_ag_ui.ToolsView

::: django_ag_ui.CapabilitiesView

::: django_ag_ui.build_agent

::: django_ag_ui.AgentConfig

::: django_ag_ui.AgentFactoryFn

::: django_ag_ui.DEFAULT_SYSTEM_PROMPT

## Configuration

::: django_ag_ui.AGUIConfig

::: django_ag_ui.RunContextConfig

::: django_ag_ui.ContextDelivery

::: django_ag_ui.build_ag_ui_config

## Policy and audit

::: django_ag_ui.AuditLogger

::: django_ag_ui.AuditCapability

::: django_ag_ui.AuditEvent

::: django_ag_ui.NullAuditLogger

::: django_ag_ui.LoggingAuditLogger


## Rate limiting

The seam both spending routes take — the agent endpoint via `throttle=` and
`transcribe/` via `transcribe_throttle=` — the runs nobody posted via `headless_throttle=`, and
the searches of `mentions/` via `mentions_throttle=`. See
[`throttle=`](configuration.md#throttle) for the contract and its ordering.

::: django_ag_ui.Throttle

::: django_ag_ui.FixedWindowThrottle

## Conversation persistence

::: django_ag_ui.ConversationStore

::: django_ag_ui.Conversation

::: django_ag_ui.ConversationMeta

::: django_ag_ui.NullConversationStore

::: django_ag_ui.ScopedConversationStore

!!! warning "It does not keep a chat's threads"
    A run saves after Django has saved the session, so its thread is gone after the run,
    within the same browser session too. See
    [Configuration](configuration.md#the-session-store-does-not-keep-a-chats-threads).

::: django_ag_ui.DjangoSessionConversationStore

::: django_ag_ui.ModelConversationStore


::: django_ag_ui.ThreadsView

::: django_ag_ui.MountIdentity

::: django_ag_ui.ThreadActivitySource

::: django_ag_ui.DrawnSurfaces

::: django_ag_ui.ChildThreads

::: django_ag_ui.ThreadActivity

### Reference store (opt-in)

The `django_spec_agents.contrib.store` app ships a ready-to-use durable store. Add it
to `INSTALLED_APPS`, run `migrate`, then set
`conversation_store=` to
`django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore`.
Projects that don't opt in get no model and no migration.

::: django_spec_agents.contrib.store.default_conversation_store.DefaultConversationStore

::: django_spec_agents.contrib.store.models.StoredConversation

## Step persistence

The durable run / event / snapshot ledger behind `resume/`, `fork/` and `runs/`.
The store itself is a `request -> StepStore` factory from
`pydantic-ai-harness` (the reference one is
`django_spec_agents.contrib.store.default_step_store.DefaultStepStore`); this
is the wrapper that keeps two endpoints' ledgers apart, the way
[`ScopedConversationStore`][django_ag_ui.ScopedConversationStore] does for
thread history.

::: django_ag_ui.ScopedStepStore

## File uploads

::: django_ag_ui.AttachmentStore

::: django_ag_ui.AttachmentRef

::: django_ag_ui.OpenedAttachment

::: django_ag_ui.NullAttachmentStore

::: django_ag_ui.ModelAttachmentStore


::: django_ag_ui.AttachmentsView

### Reference attachment store (opt-in)

The same `django_spec_agents.contrib.store` app ships a ready-to-use durable file
store. With the app installed and migrated, set
`attachment_store=` to
`django_spec_agents.contrib.store.default_attachment_store.DefaultAttachmentStore`. The
bytes go to Django `Storage` (S3/GCS via `STORAGES` / `DEFAULT_FILE_STORAGE`);
projects that don't opt in get no model and no migration.

::: django_spec_agents.contrib.store.default_attachment_store.DefaultAttachmentStore

::: django_spec_agents.contrib.store.models.StoredAttachment

## Voice input

::: django_ag_ui.TranscriptionBackend

::: django_ag_ui.NullTranscriptionBackend


::: django_ag_ui.TranscribeView

### Reference transcription backend (opt-in)

A ready-to-use backend over any OpenAI-compatible `/audio/transcriptions`
endpoint. Install the `[openai]` extra and set
`transcription_backend=` to
`django_ag_ui.contrib.transcription.openai_transcription_backend.OpenAITranscriptionBackend`;
subclass it to change the model or point at another OpenAI-compatible server.

::: django_ag_ui.contrib.transcription.openai_transcription_backend.OpenAITranscriptionBackend

## Charts

::: django_ag_ui.ChartSpec

::: django_ag_ui.ChartSeries

::: django_ag_ui.ChartKind

::: django_ag_ui.chart_activity

::: django_ag_ui.chart_points_delta

::: django_ag_ui.CHART_ACTIVITY_TYPE

## A2UI surfaces

::: django_ag_ui.a2ui_activity

::: django_ag_ui.A2UI_ACTIVITY_TYPE

::: django_ag_ui.A2UI_SCHEMA_CONTEXT_DESCRIPTION

## Follow-up suggestions

::: django_ag_ui.suggestions_activity

::: django_ag_ui.SUGGESTIONS_ACTIVITY_TYPE

::: django_ag_ui.MAX_SUGGESTIONS

::: django_ag_ui.MAX_SUGGESTION_CHARS

## Sub-agent progress

::: django_ag_ui.SubAgentObserver

::: django_ag_ui.SUBAGENT_EVENT_NAME

## Host data invalidation

::: django_ag_ui.publish_invalidation

::: django_ag_ui.resource_invalidation

::: django_ag_ui.INVALIDATE_EVENT_NAME

::: django_ag_ui.ROUTINES_KEY

::: django_ag_ui.WIDGETS_KEY

## Internal helpers

These are not part of the public re-export surface but are referenced from the
guides.


::: django_spec_agents.agent.build_model.build_model

::: django_spec_agents.agent.build_tool_catalog.build_tool_catalog

::: django_spec_agents.integrations.mcp.MCPToolset

::: django_spec_agents.agent.attachment_toolset.build_attachment_toolset
