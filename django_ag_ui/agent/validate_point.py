from __future__ import annotations

import math

from django_ag_ui.constants import MAX_MAGNITUDE


def validate_point(where: str, point: object) -> None:
    """Refuse a number the client will not read, naming ``where`` it came from."""
    if isinstance(point, bool) or not isinstance(point, int | float):
        raise ValueError(
            f"{where} has a point of type {type(point).__name__}; the client reads only "
            f"JSON numbers, so convert it (float(...)) before charting"
        )
    if not math.isfinite(point):
        raise ValueError(
            f"{where} has a non-finite point ({point!r}); it serialises as null and the "
            f"client refuses the whole spec"
        )
    if abs(point) > MAX_MAGNITUDE:
        raise ValueError(
            f"{where} has a point of magnitude {abs(point):.3g}, over the client's "
            f"{MAX_MAGNITUDE:.0e} limit; it would be dropped on arrival with nothing reported"
        )


__all__ = ["validate_point"]
