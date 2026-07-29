from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

from ..errors import OperationCancelled


class WorkerSignals(QObject):
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal(str)
    progress = Signal(str, int, int)


class Worker(QRunnable):
    """Run a cancellable application use case outside the GUI thread."""

    def __init__(
        self,
        function: Callable[[threading.Event, Callable[..., None]], Any],
    ) -> None:
        super().__init__()
        self.function = function
        self.cancel_event = threading.Event()
        self.signals = WorkerSignals()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            result = self.function(
                self.cancel_event,
                self.signals.progress.emit,
            )
        except OperationCancelled as exc:
            self.signals.cancelled.emit(str(exc))
        except Exception as exc:  # UI boundary
            self.signals.failed.emit(str(exc))
        else:
            self.signals.finished.emit(result)


class ThumbnailSignals(QObject):
    ready = Signal(int, str, bytes)
    failed = Signal(int, str, str)
    done = Signal(int, str)


class ThumbnailJob(QRunnable):
    def __init__(
        self,
        generation: int,
        session: Any,
        asset_id: str,
        renderer: Callable[[Any, str], bytes],
    ) -> None:
        super().__init__()
        self.generation = generation
        self.session = session
        self.asset_id = asset_id
        self.renderer = renderer
        self.signals = ThumbnailSignals()

    def run(self) -> None:
        try:
            self.signals.ready.emit(
                self.generation,
                self.asset_id,
                self.renderer(self.session, self.asset_id),
            )
        except Exception as exc:  # UI boundary
            self.signals.failed.emit(
                self.generation,
                self.asset_id,
                str(exc),
            )
        finally:
            self.signals.done.emit(self.generation, self.asset_id)
