from __future__ import annotations

import copy
from typing import Any

_OPS = ("add", "remove", "replace", "move", "copy", "test")


def apply_json_patch(document: Any, patch: Any) -> Any:
    """A copy patched as the client patches, bar odd cases it takes; ``ValueError`` if refused."""
    if not isinstance(patch, list):
        raise ValueError("a patch is a list of operations")
    result = copy.deepcopy(document)
    for operation in patch:
        result = _apply(result, operation)
    return result


def _apply(document: Any, operation: Any) -> Any:
    if not isinstance(operation, dict) or operation.get("op") not in _OPS:
        raise ValueError("not an operation")
    kind, path = operation["op"], operation.get("path")
    if not isinstance(path, str) or (path and not path.startswith("/")):
        raise ValueError("a path is empty or starts with a slash")
    tokens = _tokens(path)
    if kind in ("move", "copy"):
        source = operation.get("from")
        if not isinstance(source, str):
            raise ValueError("move and copy name a from path")
        value = copy.deepcopy(_get(document, _tokens(source)))
        if kind == "move":
            if tokens and not _takes(_get(document, tokens[:-1]), tokens[-1]):
                raise ValueError("the path does not resolve before the move")
            document = _remove(document, _tokens(source))
        return _add(document, tokens, value)
    if kind == "remove":
        return _remove(document, tokens)
    if "value" not in operation:
        raise ValueError("add, replace and test carry a value")
    value = copy.deepcopy(operation["value"])
    if kind == "test":
        if not _equal(_get(document, tokens), value):
            raise ValueError("a test failed")
        return document
    return _add(document, tokens, value) if kind == "add" else _replace(document, tokens, value)


def _tokens(path: str) -> list[str]:
    tokens = [t.replace("~1", "/").replace("~0", "~") for t in path.split("/")[1:]]
    for before, token in zip([None, *tokens], tokens, strict=False):
        if token == "__proto__" or (token == "prototype" and before == "constructor"):
            raise ValueError("a prototype path is refused")
    return tokens


def _slot(node: Any, token: str) -> str | int:
    """The key or index of an existing child, as the client's validator resolves one."""
    if isinstance(node, dict) and token in node:
        return token
    index = _index(token) if isinstance(node, list) else None
    if index is not None and index < len(node):
        return index
    raise ValueError("the path does not resolve")


def _index(token: str) -> int | None:
    """``token`` as a list index with no leading zero, which the client does not resolve."""
    if token.isascii() and token.isdigit() and (token == "0" or token[0] != "0"):
        return int(token)
    return None


def _get(document: Any, tokens: list[str]) -> Any:
    for token in tokens:
        document = document[_slot(document, token)]
    return document


def _takes(parent: Any, key: str) -> bool:
    """Whether ``parent`` has room for a child named ``key``, whatever its position."""
    if isinstance(parent, list):
        return key == "-" or (key.isascii() and key.isdigit())
    return isinstance(parent, dict)


def _add(document: Any, tokens: list[str], value: Any) -> Any:
    if not tokens:
        return value
    parent, key = _get(document, tokens[:-1]), tokens[-1]
    if isinstance(parent, dict):
        parent[key] = value
    elif isinstance(parent, list) and key == "-":
        parent.append(value)
    elif isinstance(parent, list) and key.isascii() and key.isdigit() and int(key) <= len(parent):
        parent.insert(int(key), value)
    else:
        raise ValueError("the path cannot take an add")
    return document


def _remove(document: Any, tokens: list[str]) -> Any:
    if not tokens:
        return None
    parent = _get(document, tokens[:-1])
    del parent[_slot(parent, tokens[-1])]
    return document


def _replace(document: Any, tokens: list[str], value: Any) -> Any:
    if not tokens:
        return value
    parent = _get(document, tokens[:-1])
    parent[_slot(parent, tokens[-1])] = value
    return document


def _equal(left: Any, right: Any) -> bool:
    """JSON equality, where a boolean is never a number, as the client compares."""
    if isinstance(left, bool) or isinstance(right, bool):
        return left is right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(left[k], right[k]) for k in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(map(_equal, left, right))
    return left == right


__all__ = ["apply_json_patch"]
