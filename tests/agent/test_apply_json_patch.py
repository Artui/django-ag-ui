from __future__ import annotations

from typing import Any

import pytest

from django_ag_ui.agent.apply_json_patch import apply_json_patch

_DOC = {"a": {"b": [1, 2]}, "n": None, "flag": True, "x/y": 1, "t~": 2, "~1": 3, "s": ["0", "1"]}


def _op(kind: str, path: str, **more: Any) -> dict[str, Any]:
    return {"op": kind, "path": path} | more


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (_op("add", "/a/c", value=3), {"a": {"b": [1, 2], "c": 3}}),
        (_op("add", "/a/b/1", value=9), {"a": {"b": [1, 9, 2]}}),
        (_op("add", "/a/b/2", value=9), {"a": {"b": [1, 2, 9]}}),
        (_op("add", "/a/b/-", value=9), {"a": {"b": [1, 2, 9]}}),
        (_op("add", "/a/b", value=None), {"a": {"b": None}}),
        (_op("remove", "/a/b/0"), {"a": {"b": [2]}}),
        (_op("replace", "/a/b/1", value=7), {"a": {"b": [1, 7]}}),
        (_op("replace", "/n", value=[]), {"n": []}),
        (_op("move", "/m", **{"from": "/a/b/0"}), {"a": {"b": [2]}, "m": 1}),
        (_op("copy", "/m", **{"from": "/a/b"}), {"a": {"b": [1, 2]}, "m": [1, 2]}),
        (_op("replace", "/x~1y", value=5), {"x/y": 5}),
        (_op("replace", "/t~0", value=5), {"t~": 5}),
        (_op("replace", "/~01", value=5), {"~1": 5}),
        (_op("test", "/a", value={"b": [1, 2]}), {}),
        (_op("test", "/n", value=None), {}),
        (_op("test", "/flag", value=True), {}),
        (_op("test", "/a/b/0", value=1.0), {}),
    ],
)
def test_an_operation_changes_only_what_it_names(
    operation: dict[str, Any], expected: dict[str, Any]
) -> None:
    result = apply_json_patch(_DOC, [operation])

    assert result == _DOC | expected


def test_a_remove_takes_the_key_out() -> None:
    assert apply_json_patch(_DOC, [_op("remove", "/n")]) == {
        k: v for k, v in _DOC.items() if k != "n"
    }


@pytest.mark.parametrize(
    ("operation", "expected"),
    [
        (_op("add", "", value=[1]), [1]),
        (_op("replace", "", value="x"), "x"),
        (_op("remove", ""), None),
        (_op("move", "", **{"from": "/a"}), {"b": [1, 2]}),
        (_op("copy", "", **{"from": "/a/b"}), [1, 2]),
        (_op("test", "", value=_DOC), _DOC),
    ],
)
def test_an_empty_path_names_the_whole_document(operation: dict[str, Any], expected: Any) -> None:
    assert apply_json_patch(_DOC, [operation]) == expected


def test_a_patch_applies_in_order_and_leaves_the_document_it_was_given_alone() -> None:
    document = {"list": [1]}
    ops = [_op("add", "/list/-", value=2), _op("copy", "/list/0", **{"from": "/list/1"})]

    assert apply_json_patch(document, ops) == {"list": [2, 1, 2]}
    assert document == {"list": [1]}


def test_a_value_is_copied_in_so_a_later_operation_does_not_reach_back_into_the_patch() -> None:
    ops = [_op("add", "/k", value=[1]), _op("add", "/k/-", value=2)]

    assert apply_json_patch({}, ops) == {"k": [1, 2]}
    assert ops[0]["value"] == [1]


@pytest.mark.parametrize(
    "operation",
    [
        "add",
        _op("nothing", "/a", value=1),
        {"op": "remove"},
        _op("remove", 3),
        _op("remove", "a"),
        _op("move", "/m"),
        _op("copy", "/m", **{"from": 1}),
        _op("add", "/c"),
        _op("replace", "/a"),
        _op("test", "/a"),
        _op("add", "/a/b/3", value=1),
        _op("add", "/a/b/x", value=1),
        _op("add", "/a/b/-1", value=1),
        _op("add", "/a/b/²", value=1),
        _op("add", "/flag/c", value=1),
        _op("add", "/missing/c", value=1),
        _op("add", "/n/c", value=1),
        _op("add", "/a/b/-/c", value=1),
        _op("remove", "/missing"),
        _op("remove", "/a/b/2"),
        _op("remove", "/flag/c"),
        _op("replace", "/a/c", value=1),
        _op("replace", "/a/b/2", value=1),
        _op("replace", "/a/b/-", value=1),
        _op("move", "/m", **{"from": "/missing"}),
        _op("copy", "/m", **{"from": "/a/b/5"}),
        _op("test", "/a/b/0", value=2),
        _op("test", "/missing", value=1),
        _op("test", "/flag", value=1),
        _op("test", "/flag", value=False),
        _op("test", "/a/b/0", value=True),
        _op("test", "/a", value={"b": [1, 3]}),
        _op("test", "/a", value={"c": [1, 2]}),
        _op("test", "/a", value={"b": [1, 2], "c": 1}),
        _op("test", "/a/b", value=[1]),
        _op("test", "/a/b", value={"0": 1}),
        _op("test", "/a/b/0", value="1"),
        _op("test", "/a", value=[1, 2]),
        _op("test", "/s", value={"0": 1, "1": 2}),
        _op("test", "/a/b/\u0660", value=1),
        _op("test", "/a/b/+1", value=2),
        _op("remove", "/a/0"),
        _op("test", "/flag/0", value=1),
        _op("add", "/a/b/\u0661", value=1),
        _op("add", "/flag/-", value=1),
        _op("add", "/flag/0", value=1),
        _op("add", "/n/0", value=1),
    ],
)
def test_an_operation_the_client_refuses_fails_the_whole_patch(operation: Any) -> None:
    with pytest.raises(ValueError, match="."):
        apply_json_patch(_DOC, [_op("add", "/ok", value=1), operation])


def test_a_move_or_copy_takes_a_copy_not_a_second_name_for_the_value() -> None:
    ops = [_op("copy", "/m", **{"from": "/a/b"}), _op("add", "/m/-", value=3)]

    assert apply_json_patch(_DOC, ops)["a"]["b"] == [1, 2]


def test_a_patch_that_is_not_a_list_fails() -> None:
    with pytest.raises(ValueError, match="list"):
        apply_json_patch({}, {"op": "add", "path": "/a", "value": 1})
