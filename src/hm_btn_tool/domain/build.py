from __future__ import annotations

from dataclasses import dataclass

from ..errors import BuildError


@dataclass(frozen=True)
class LogicalPatch:
    feature: str
    start_lba: int
    logical_offset: int
    data: bytes
    source_label: str = ""

    @property
    def end_offset(self) -> int:
        return self.logical_offset + len(self.data)


class PatchSet:
    """Ordered, conflict-checked logical writes for a disc build."""

    def __init__(self) -> None:
        self._operations: list[LogicalPatch] = []

    @property
    def operations(self) -> tuple[LogicalPatch, ...]:
        return tuple(self._operations)

    def add(self, operation: LogicalPatch) -> None:
        if operation.logical_offset < 0:
            raise BuildError("patch offset must not be negative")
        if not operation.data:
            return
        for existing in self._operations:
            if existing.start_lba != operation.start_lba:
                continue
            start = max(existing.logical_offset, operation.logical_offset)
            end = min(existing.end_offset, operation.end_offset)
            if start >= end:
                continue
            existing_slice = existing.data[
                start - existing.logical_offset : end - existing.logical_offset
            ]
            new_slice = operation.data[
                start - operation.logical_offset : end - operation.logical_offset
            ]
            if existing_slice != new_slice:
                left = existing.source_label or existing.feature
                right = operation.source_label or operation.feature
                raise BuildError(
                    f"conflicting logical patches overlap: {left} and {right}"
                )
        self._operations.append(operation)
