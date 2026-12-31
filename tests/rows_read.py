from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from django.db import models


@contextmanager
def rows_read(*read: type[models.Model]) -> Iterator[list[str]]:
    """The model of each row that is loaded from the database while this is open."""
    seen: list[str] = []
    with pytest.MonkeyPatch.context() as patch:
        for model in read:
            patch.setattr(model, "from_db", classmethod(_noting(model.from_db.__func__, seen)))  # ty: ignore[unresolved-attribute]
        yield seen


def _noting(load: Any, seen: list[str]) -> Any:
    def from_db(cls: type[models.Model], *args: Any, **kwargs: Any) -> Any:
        seen.append(cls.__name__)
        return load(cls, *args, **kwargs)

    return from_db
