from django_spec_agents import (
    X_CATEGORY_KEY,
    X_CONFIRM_KEY,
    X_DESTRUCTIVE_KEY,
    X_SUMMARY_KEY,
    AgentConfig,
    AgentFactoryFn,
    AttachmentRef,
    AttachmentStore,
    AuditCapability,
    AuditEvent,
    AuditLogger,
    Conversation,
    ConversationMeta,
    ConversationStore,
    DjangoSessionConversationStore,
    LoggingAuditLogger,
    ModelAttachmentStore,
    ModelConversationStore,
    NullAttachmentStore,
    NullAuditLogger,
    NullConversationStore,
    OpenedAttachment,
    ScopedConversationStore,
    ToolBinding,
    ToolCategory,
    ToolFailureConfig,
    ToolFailurePolicy,
    ToolGuard,
    ToolGuardConfig,
    ToolRegistry,
    ToolSpec,
    build_agent,
    build_input_schema,
    tool,
)

from django_ag_ui.agent.a2ui_activity import a2ui_activity
from django_ag_ui.agent.agent_session import AgentSession
from django_ag_ui.agent.agents_directory import AgentsDirectory
from django_ag_ui.agent.agui_headless_runner import AGUIHeadlessRunner
from django_ag_ui.agent.agui_server import AGUIServer
from django_ag_ui.agent.capabilities_view import CapabilitiesView
from django_ag_ui.agent.chart_activity import CHART_ACTIVITY_TYPE, chart_activity
from django_ag_ui.agent.chart_points_delta import chart_points_delta
from django_ag_ui.agent.claim_lapsed_error import ClaimLapsedError
from django_ag_ui.agent.compaction_observer import CompactionObserver
from django_ag_ui.agent.django_agui_view import DjangoAGUIView
from django_ag_ui.agent.fixed_window_throttle import FixedWindowThrottle
from django_ag_ui.agent.guides_offered import GUIDES_OFFERED_EVENT_NAME, guides_offered
from django_ag_ui.agent.headless_throttled_error import HeadlessThrottledError
from django_ag_ui.agent.inject_compaction_events import COMPACTION_ACTIVITY_TYPE
from django_ag_ui.agent.park_run import ParkRun
from django_ag_ui.agent.partial_answer_error import PartialAnswerError
from django_ag_ui.agent.publish_invalidation import (
    INVALIDATION_SINK,
    publish_invalidation,
)
from django_ag_ui.agent.resource_invalidation import (
    INVALIDATE_EVENT_NAME,
    ROUTINES_KEY,
    WIDGETS_KEY,
    resource_invalidation,
)
from django_ag_ui.agent.start_from_sync import start_from_sync
from django_ag_ui.agent.subagent_observer import SubAgentObserver
from django_ag_ui.agent.subagent_progress import SUBAGENT_EVENT_NAME
from django_ag_ui.agent.suggestions_activity import (
    MAX_SUGGESTION_CHARS,
    MAX_SUGGESTIONS,
    SUGGESTIONS_ACTIVITY_TYPE,
    suggestions_activity,
)
from django_ag_ui.agent.system_prompt import DEFAULT_SYSTEM_PROMPT
from django_ag_ui.agent.thread_busy_error import ThreadBusyError
from django_ag_ui.agent.tools_view import ToolsView
from django_ag_ui.agent.types.before_chat_run import BeforeChatRun
from django_ag_ui.agent.types.chart_kind import ChartKind
from django_ag_ui.agent.types.chart_series import ChartSeries
from django_ag_ui.agent.types.chart_spec import ChartSpec
from django_ag_ui.agent.types.throttle import Throttle
from django_ag_ui.agent.work_item_thread_error import WorkItemThreadError
from django_ag_ui.answers.answers_server import AnswersServer
from django_ag_ui.answers.types.answer_skill import AnswerSkill
from django_ag_ui.answers.types.answer_subject import AnswerSubject
from django_ag_ui.answers.types.before_run import BeforeRun
from django_ag_ui.config.build_ag_ui_config import build_ag_ui_config
from django_ag_ui.config.types.ag_ui_config import AGUIConfig
from django_ag_ui.config.types.context_delivery import ContextDelivery
from django_ag_ui.config.types.run_context_config import RunContextConfig
from django_ag_ui.constants import (
    A2UI_ACTIVITY_TYPE,
    A2UI_SCHEMA_CONTEXT_DESCRIPTION,
    MAX_LABELS,
    MAX_MAGNITUDE,
    MAX_POINTS,
)
from django_ag_ui.mentions.agent_mention_source import agent_mention_source
from django_ag_ui.mentions.types.agent_mention_source import AgentMentionSource
from django_ag_ui.mentions.types.mention_match import MentionMatch
from django_ag_ui.mentions.types.mention_ref import MentionRef
from django_ag_ui.mentions.types.mention_source import MentionSource
from django_ag_ui.persistence.attachments_view import AttachmentsView
from django_ag_ui.persistence.drawn_surfaces import DrawnSurfaces
from django_ag_ui.persistence.null_transcription_backend import NullTranscriptionBackend
from django_ag_ui.persistence.scoped_step_store import ScopedStepStore
from django_ag_ui.persistence.threads_view import ThreadsView
from django_ag_ui.persistence.transcribe_view import TranscribeView
from django_ag_ui.persistence.types.child_threads import ChildThreads
from django_ag_ui.persistence.types.mount_identity import MountIdentity
from django_ag_ui.persistence.types.thread_activity import ThreadActivity
from django_ag_ui.persistence.types.thread_activity_source import ThreadActivitySource
from django_ag_ui.persistence.types.transcription_backend import TranscriptionBackend
from django_ag_ui.skills.skill_registry import SkillRegistry
from django_ag_ui.skills.skills_changed import SKILLS_CHANGED_EVENT_NAME
from django_ag_ui.skills.types.skill_spec import SkillSpec
from django_ag_ui.version import __version__

# The block imported from ``django_spec_agents`` above is re-exported
# **permanently**: those symbols moved into the shared agent-host substrate, but
# ``from django_ag_ui import ToolRegistry`` (and friends) keeps working for good,
# so downstream projects never have to chase the move. The public surface below
# is unchanged from before the extraction.
__all__ = [
    "A2UI_ACTIVITY_TYPE",
    "A2UI_SCHEMA_CONTEXT_DESCRIPTION",
    "CHART_ACTIVITY_TYPE",
    "MAX_SUGGESTIONS",
    "MAX_SUGGESTION_CHARS",
    "SUGGESTIONS_ACTIVITY_TYPE",
    "SUBAGENT_EVENT_NAME",
    "INVALIDATE_EVENT_NAME",
    "ROUTINES_KEY",
    "WIDGETS_KEY",
    "SKILLS_CHANGED_EVENT_NAME",
    "GUIDES_OFFERED_EVENT_NAME",
    "guides_offered",
    "INVALIDATION_SINK",
    "MAX_LABELS",
    "MAX_MAGNITUDE",
    "MAX_POINTS",
    "COMPACTION_ACTIVITY_TYPE",
    "ChartKind",
    "ChartSeries",
    "ChartSpec",
    "a2ui_activity",
    "agent_mention_source",
    "chart_activity",
    "suggestions_activity",
    "publish_invalidation",
    "resource_invalidation",
    "chart_points_delta",
    "CompactionObserver",
    "SubAgentObserver",
    "AGUIConfig",
    "DEFAULT_SYSTEM_PROMPT",
    "AGUIServer",
    "AnswerSkill",
    "AnswerSubject",
    "AnswersServer",
    "BeforeChatRun",
    "BeforeRun",
    "AgentsDirectory",
    "AGUIHeadlessRunner",
    "ClaimLapsedError",
    "start_from_sync",
    "AgentConfig",
    "AgentFactoryFn",
    "AgentMentionSource",
    "AgentSession",
    "ParkRun",
    "AttachmentRef",
    "AttachmentStore",
    "AttachmentsView",
    "AuditCapability",
    "AuditEvent",
    "AuditLogger",
    "CapabilitiesView",
    "Conversation",
    "ConversationMeta",
    "ConversationStore",
    "DjangoAGUIView",
    "DjangoSessionConversationStore",
    "DrawnSurfaces",
    "FixedWindowThrottle",
    "HeadlessThrottledError",
    "LoggingAuditLogger",
    "MentionMatch",
    "MentionRef",
    "MentionSource",
    "ModelAttachmentStore",
    "ModelConversationStore",
    "NullAttachmentStore",
    "MountIdentity",
    "NamedAgentEditorView",
    "NullAuditLogger",
    "NullConversationStore",
    "NullTranscriptionBackend",
    "OpenedAttachment",
    "PartialAnswerError",
    "ContextDelivery",
    "RunContextConfig",
    "SkillEditorView",
    "SkillRegistry",
    "SkillSpec",
    "ThreadActivity",
    "ThreadBusyError",
    "ThreadActivitySource",
    "ChildThreads",
    "ThreadsView",
    "Throttle",
    "ToolBinding",
    "ToolFailureConfig",
    "ToolFailurePolicy",
    "ToolGuard",
    "ToolGuardConfig",
    "ToolCategory",
    "ScopedConversationStore",
    "ScopedStepStore",
    "ToolRegistry",
    "ToolSpec",
    "ToolsView",
    "TranscribeView",
    "TranscriptionBackend",
    "WorkItemThreadError",
    "X_CATEGORY_KEY",
    "X_CONFIRM_KEY",
    "X_DESTRUCTIVE_KEY",
    "X_SUMMARY_KEY",
    "__version__",
    "build_ag_ui_config",
    "build_agent",
    "build_input_schema",
    "tool",
]


def __getattr__(name: str) -> type:
    """An editor view on first use: its module imports a model, so needs the app registry."""
    if name == "SkillEditorView":
        from django_ag_ui.skills.skill_editor_view import SkillEditorView  # noqa: PLC0415 - needs the app registry

        return SkillEditorView
    if name == "NamedAgentEditorView":
        from django_ag_ui.agent.named_agents.named_agent_editor_view import (  # noqa: PLC0415 - needs the app registry
            NamedAgentEditorView,
        )

        return NamedAgentEditorView
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
