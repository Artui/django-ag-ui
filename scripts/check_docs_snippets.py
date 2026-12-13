from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import os
import pathlib
import re
import sys
import textwrap
from typing import Any

import django

# The info string after ``python`` is optional: mkdocs-material titles a fence
# with ``python title="urls.py"``, and those are the copy-paste-this-into-your-
# project examples. Matching only a bare ```python skipped every one of them
# while still reporting a clean run — the failure this whole script exists to
# prevent, in the script itself.
FENCE = re.compile(r"```python[^\n]*\n(.*?)```", re.S)

# Stands in for a snippet argument whose value is irrelevant: only whether it
# can be passed at all is being checked.
_PLACEHOLDER = object()


def _iter_fences(root: pathlib.Path) -> list[tuple[pathlib.Path, int, str]]:
    sources = sorted(root.joinpath("docs").rglob("*.md"))
    readme = root / "README.md"
    if readme.exists():
        sources.append(readme)
    fences: list[tuple[pathlib.Path, int, str]] = []
    for path in sources:
        for index, match in enumerate(FENCE.finditer(path.read_text()), start=1):
            fences.append((path, index, textwrap.dedent(match.group(1))))
    return fences


def _is_readers_own_code(module: str) -> bool:
    """Whether ``module``'s root package is absent, so it stands in for the reader's project."""
    root = module.split(".")[0]
    try:
        return importlib.util.find_spec(root) is None
    except (ImportError, ValueError):
        return False


def _resolve_imports(tree: ast.AST) -> tuple[dict[str, Any], list[str]]:
    """Map each imported name to the live object, collecting failures."""
    resolved: dict[str, Any] = {}
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        if node.level or _is_readers_own_code(node.module):
            continue
        try:
            module = importlib.import_module(node.module)
        except Exception as exc:  # noqa: BLE001 - report it, don't abort the run
            problems.append(f"cannot import {node.module!r}: {exc}")
            continue
        for alias in node.names:
            if not hasattr(module, alias.name):
                problems.append(f"{node.module!r} has no {alias.name!r}")
                continue
            resolved[alias.asname or alias.name] = getattr(module, alias.name)
    return resolved, problems


def _check_calls(tree: ast.AST, resolved: dict[str, Any]) -> list[str]:
    """Bind every resolvable call to its real signature, so positional-to-keyword-only fails."""
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        target = resolved.get(node.func.id)
        if target is None or not (inspect.isclass(target) or inspect.isfunction(target)):
            continue
        try:
            signature = inspect.signature(target)
        except (TypeError, ValueError):
            continue
        problems.extend(_bind_problems(node, signature))
    return problems


def _bind_problems(node: ast.Call, signature: inspect.Signature) -> list[str]:
    """Bind a call partially (omissions are fine); starred calls are skipped, arity unknowable."""
    name = node.func.id if isinstance(node.func, ast.Name) else "call"
    if any(isinstance(a, ast.Starred) for a in node.args) or any(
        k.arg is None for k in node.keywords
    ):
        return []
    try:
        signature.bind_partial(
            *[_PLACEHOLDER] * len(node.args),
            **{k.arg: _PLACEHOLDER for k in node.keywords if k.arg is not None},
        )
    except TypeError as exc:
        return [f"{name}(...) does not match its signature {signature}: {exc}"]
    return []


def main() -> int:
    # Without a settings module every Django-dependent import reads as a failure.
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.conftest_settings")
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
    django.setup()

    root = pathlib.Path(__file__).resolve().parent.parent
    failures: list[str] = []
    checked = 0
    for path, index, source in _iter_fences(root):
        where = f"{path.relative_to(root)} fence #{index}"
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            failures.append(f"{where}: does not parse — {exc.msg} (line {exc.lineno})")
            continue
        checked += 1
        resolved, problems = _resolve_imports(tree)
        problems += _check_calls(tree, resolved)
        failures.extend(f"{where}: {problem}" for problem in problems)

    if failures:
        print(f"Documentation drift ({len(failures)}):", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return 1
    print(f"Checked {checked} Python snippets against the installed packages. Clean.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
