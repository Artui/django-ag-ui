from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

from pydantic_ai import BinaryImage
from pydantic_ai.messages import FilePart
from pydantic_ai.models import StreamedResponse
from pydantic_ai.models.function import FunctionModel, FunctionStreamedResponse


class _Painted(FunctionStreamedResponse):
    def _map_item(self, item: Any) -> Iterator[Any]:
        if isinstance(item, bytes):
            part = FilePart(content=BinaryImage(data=item, media_type="image/png"))
            yield self._parts_manager.handle_part(vendor_part_id=item.decode(), part=part)
        else:
            yield from super()._map_item(item)


class PaintingModel(FunctionModel):
    """A function model that makes a picture of each ``bytes`` its function yields."""

    @asynccontextmanager
    async def request_stream(self, *args: Any, **kwargs: Any) -> AsyncIterator[StreamedResponse]:
        async with super().request_stream(*args, **kwargs) as response:
            yield _Painted(
                model_request_parameters=response.model_request_parameters,
                _model_name=response.model_name,
                _iter=response._iter,
            )


__all__ = ["PaintingModel"]
