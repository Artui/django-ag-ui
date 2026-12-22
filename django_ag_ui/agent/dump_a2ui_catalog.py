from __future__ import annotations

import json
from typing import Any

from django.core.exceptions import ImproperlyConfigured

from django_ag_ui.agent.utils import usable_a2ui_catalog


def dump_a2ui_catalog(catalog: Any) -> str:
    """The host's ``catalog`` as a page posts it, refused where a posted one would be ignored."""
    try:
        value = json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError, RecursionError) as error:
        raise ImproperlyConfigured(f"a2ui_catalog is not a JSON document: {error}") from error
    if usable_a2ui_catalog(value) is None:
        raise ImproperlyConfigured(
            "a2ui_catalog must be the catalog the pages register: an object with a non-empty "
            "string catalogId and an object of components, each itself an object"
        )
    return value


__all__ = ["dump_a2ui_catalog"]
