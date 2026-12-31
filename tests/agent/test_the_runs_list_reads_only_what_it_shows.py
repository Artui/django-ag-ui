from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from asgiref.sync import async_to_sync
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django_spec_agents.contrib.store.default_step_store import DefaultStepStore
from django_spec_agents.contrib.store.models import StoredRun, StoredSnapshot
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai_harness.step_persistence import ContinuableSnapshot, RunRecord

from django_ag_ui import ScopedStepStore, build_ag_ui_config
from django_ag_ui.agent.runs_view import RunsView
from tests.authed_request_factory import AuthedRequestFactory, authenticated_user
from tests.rows_read import rows_read
from tests.unlimited_store import UnlimitedStore

pytestmark = pytest.mark.django_db

_NOON = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


def _request(user: Any) -> Any:
    request = AuthedRequestFactory().get("/runs/")
    request.user = user
    return request


def _record(factory: Any, user: Any, runs: range, *, prefix: str = "r") -> None:
    """Store ``runs``, two to a minute, so that some start together; every third has no snapshot."""
    store = factory(_request(user))
    for n in runs:
        at, run_id = _NOON + timedelta(minutes=n // 2), f"{prefix}{n}"
        async_to_sync(store.register_run)(
            RunRecord(run_id=run_id, conversation_id=f"t{n}", started_at=at)
        )
        if n % 3 == 0:
            continue
        said = [ModelRequest(parts=[UserPromptPart(content=f"ask {n}")])]
        async_to_sync(store.save_snapshot)(
            ContinuableSnapshot(run_id=run_id, step_index=0, messages=said, timestamp=at)
        )


def _rows(factory: Any, user: Any, limit: int) -> list[dict[str, Any]]:
    view: Any = RunsView(factory, config=build_ag_ui_config(run_list_limit=limit))
    return json.loads(async_to_sync(view)(_request(user)).content)["runs"]


def _unlimited(factory: Any) -> Any:
    return lambda request: UnlimitedStore(factory(request))


def test_a_longer_history_costs_no_more_rows_and_no_more_queries() -> None:
    ann, costs = authenticated_user(), []
    for runs in (range(6), range(6, 40)):
        _record(DefaultStepStore, ann, runs)
        with (
            CaptureQueriesContext(connection) as queries,
            rows_read(StoredRun, StoredSnapshot) as read,
        ):
            assert len(_rows(DefaultStepStore, ann, 4)) == 4
        costs.append((len(queries), read.count("StoredRun")))
        assert read.count("StoredSnapshot") <= 4
    assert costs == [(2, 4), (2, 4)]


@pytest.mark.parametrize("limit", [0, 1, 5, 50])
def test_it_answers_what_a_store_without_the_limited_read_does(limit: int) -> None:
    ann = authenticated_user()
    _record(DefaultStepStore, ann, range(9))
    rows = _rows(DefaultStepStore, ann, limit)
    assert rows == _rows(_unlimited(DefaultStepStore), ann, limit)
    assert [row["run_id"] for row in rows] == [f"r{n}" for n in range(8, -1, -1)][: limit or 9]
    assert {row["continuable"] for row in rows} == ({True} if limit == 1 else {True, False})


@pytest.mark.parametrize("limit", [0, 3])
def test_each_scope_lists_its_own_newest_runs(limit: int) -> None:
    ann = authenticated_user()
    ours = ScopedStepStore(DefaultStepStore, scope="ours")
    # A scope that differs only in case, whose runs are all newer.
    theirs = ScopedStepStore(DefaultStepStore, scope="OURS")
    _record(ours, ann, range(5))
    _record(theirs, ann, range(10, 16), prefix="x")
    for factory, newest in ((ours, ["r4", "r3", "r2"]), (theirs, ["x15", "x14", "x13"])):
        rows = _rows(factory, ann, limit)
        assert [row["run_id"] for row in rows][:3] == newest
        assert rows == _rows(_unlimited(factory), ann, limit)
        assert len(rows) == (limit or {"r": 5, "x": 6}[newest[0][0]])
