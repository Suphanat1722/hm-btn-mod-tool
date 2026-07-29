from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

CancellationCheck = Callable[[], bool]


class GraphicCodec(Protocol):
    name: str

    def probe(
        self,
        data: bytes,
        archive_member_index: int,
        archive_member: str,
        *,
        is_cancelled: CancellationCheck | None = None,
    ) -> tuple[Any, ...]: ...


class GraphicsRegistry:
    """Ordered registry for first-party graphics codecs."""

    def __init__(self) -> None:
        self._codecs: dict[str, GraphicCodec] = {}

    def register(self, codec: GraphicCodec) -> None:
        if codec.name in self._codecs:
            raise ValueError(f"graphics codec is already registered: {codec.name}")
        self._codecs[codec.name] = codec

    @property
    def codecs(self) -> tuple[GraphicCodec, ...]:
        return tuple(self._codecs.values())
