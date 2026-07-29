from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from threading import Event

from ..errors import OperationCancelled


@dataclass(frozen=True)
class ProgressEvent:
    stage: str
    current: int
    total: int
    message: str = ""


ProgressSink = Callable[[ProgressEvent], None]


class CancellationToken:
    def __init__(self, event: Event | None = None) -> None:
        self._event = event or Event()

    @property
    def is_cancelled(self) -> bool:
        return self._event.is_set()

    def cancel(self) -> None:
        self._event.set()

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled:
            raise OperationCancelled("operation cancelled")

    def legacy_check(self) -> bool:
        return self.is_cancelled


def null_progress(_event: ProgressEvent) -> None:
    return None
