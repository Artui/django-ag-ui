from __future__ import annotations

import importlib

import pytest

# What the published 0.115.0 defined in each module that has since been renamed or split.
_MOVED: dict[str, list[str]] = {
    "agent.agui_view": ["DjangoAGUIView"],
    "agent.chart_limits": ["MAX_LABELS", "MAX_MAGNITUDE", "MAX_POINTS", "validate_point"],
    "agent.compaction_observer": ["COMPACTION_SINK", "Compaction", "CompactionObserver"],
    "agent.headless_runner": ["AGUIHeadlessRunner"],
    "agent.message_citations": [
        "CITATIONS_FIELD",
        "message_citations",
        "stamp_citations",
        "with_dumped_citations",
    ],
    "agent.message_model_id": [
        "MODEL_FALLBACK_FIELD",
        "MODEL_ID_FIELD",
        "stamp_model_id",
        "with_dumped_model_id",
    ],
    "agent.prompt_metadata": ["stamp_enqueued_content", "with_prompt_metadata"],
    "agent.queued_start": ["start_from_sync"],
    "agent.reasoning_filter": ["REASONING_EVENT_TYPES", "drop_reasoning_events"],
    "agent.subagent_lifecycle": ["SubAgentLifecycleEvent", "subagent_lifecycle", "subagent_run_id"],
    "agent.subagent_progress": [
        "SUBAGENT_EVENT_NAME",
        "TASK_TEXT_LIMIT",
        "subagent_progress",
        "task_text",
    ],
    "answers.shared_run": [
        "SharedOwner",
        "sentinel",
        "shared_deps",
        "shared_requests",
        "tool_request_for",
    ],
}


@pytest.mark.parametrize(
    ("module", "name"), [(module, name) for module, names in _MOVED.items() for name in names]
)
def test_a_name_still_imports_from_where_0_115_0_defined_it(module: str, name: str) -> None:
    old = importlib.import_module(f"django_ag_ui.{module}")
    assert name in old.__all__
    assert getattr(old, name) is not None
