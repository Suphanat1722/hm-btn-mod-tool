from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ..csvio import TranslationRow, load_translation_csv, save_translation_rows


class TranslationWorkspace:
    """Owns CSV persistence and crash recovery for the editor."""

    def __init__(self, source: Path, state_root: Path) -> None:
        self.source = source
        self.state_root = state_root
        self.source_mtime_ns: int | None = None

    @property
    def recovery_path(self) -> Path:
        return self.state_root / "recovery" / "translation.csv"

    def load_source(self) -> list[TranslationRow]:
        rows = load_translation_csv(self.source)
        self.source_mtime_ns = self.source.stat().st_mtime_ns
        return rows

    def has_newer_recovery(self) -> bool:
        return (
            self.recovery_path.is_file()
            and self.source.is_file()
            and self.recovery_path.stat().st_mtime_ns > self.source.stat().st_mtime_ns
        )

    def load_recovery(self) -> list[TranslationRow]:
        return load_translation_csv(self.recovery_path)

    def source_changed_externally(self) -> bool:
        return (
            self.source_mtime_ns is not None
            and self.source.is_file()
            and self.source.stat().st_mtime_ns != self.source_mtime_ns
        )

    def save(self, rows: Sequence[TranslationRow]) -> Path | None:
        backup = save_translation_rows(rows, self.source)
        self.source_mtime_ns = self.source.stat().st_mtime_ns
        self.clear_recovery()
        return backup

    def write_recovery(self, rows: Sequence[TranslationRow]) -> None:
        save_translation_rows(
            rows,
            self.recovery_path,
            create_backup=False,
        )

    def clear_recovery(self) -> None:
        if self.recovery_path.exists():
            self.recovery_path.unlink()
