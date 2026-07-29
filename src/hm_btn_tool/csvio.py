from __future__ import annotations

import csv
import io
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .errors import FormatError
from .text import Message
from .util import atomic_write_bytes

CSV_COLUMNS = (
    "id",
    "bank",
    "record",
    "source_en",
    "translation_th",
    "status",
    "note",
    "source_hash",
    "control_signature",
)

VALID_STATUSES = {"", "todo", "draft", "final"}


@dataclass(frozen=True)
class TranslationRow:
    message_id: str
    bank: int
    record: int
    source_en: str
    translation_th: str
    status: str
    note: str
    source_hash: str
    control_signature: str


@dataclass(frozen=True)
class CsvRefreshResult:
    path: Path
    row_count: int
    preserved_count: int
    backup_path: Path | None


def load_translation_csv(path: Path | str) -> list[TranslationRow]:
    csv_path = Path(path)
    try:
        with csv_path.open("r", encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if reader.fieldnames is None:
                raise FormatError("translation CSV has no header")
            missing = [
                column for column in CSV_COLUMNS if column not in reader.fieldnames
            ]
            if missing:
                raise FormatError(
                    "translation CSV is missing columns: " + ", ".join(missing)
                )
            rows: list[TranslationRow] = []
            seen: set[str] = set()
            for line_number, raw in enumerate(reader, start=2):
                message_id = (raw["id"] or "").strip()
                if not message_id:
                    raise FormatError(f"CSV line {line_number} has an empty id")
                if message_id in seen:
                    raise FormatError(
                        f"CSV line {line_number} duplicates id {message_id}"
                    )
                seen.add(message_id)
                try:
                    bank = int(raw["bank"])
                    record = int(raw["record"])
                except (TypeError, ValueError) as exc:
                    raise FormatError(
                        f"CSV line {line_number} has invalid bank/record values"
                    ) from exc
                status = (raw["status"] or "").strip().lower()
                if status not in VALID_STATUSES:
                    raise FormatError(
                        f"CSV line {line_number} has invalid status {status!r}"
                    )
                rows.append(
                    TranslationRow(
                        message_id=message_id,
                        bank=bank,
                        record=record,
                        source_en=raw["source_en"] or "",
                        translation_th=raw["translation_th"] or "",
                        status=status,
                        note=raw["note"] or "",
                        source_hash=(raw["source_hash"] or "").strip().lower(),
                        control_signature=(raw["control_signature"] or "").strip(),
                    )
                )
    except UnicodeDecodeError as exc:
        raise FormatError("translation CSV is not valid UTF-8") from exc
    return rows


def write_translation_csv(
    messages: Iterable[Message],
    path: Path | str,
    refresh: bool = False,
) -> CsvRefreshResult:
    csv_path = Path(path)
    existing: dict[str, TranslationRow] = {}
    backup_path: Path | None = None
    if csv_path.exists():
        if not refresh:
            raise FileExistsError(
                f"{csv_path} already exists; use refresh mode to preserve translations"
            )
        existing = {row.message_id: row for row in load_translation_csv(csv_path)}
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = csv_path.with_name(
            f"{csv_path.stem}.backup-{stamp}{csv_path.suffix}"
        )
        shutil.copy2(csv_path, backup_path)

    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
    writer.writeheader()
    count = 0
    preserved = 0
    for message in messages:
        previous = existing.get(message.message_id)
        if previous is not None:
            translation = previous.translation_th
            status = previous.status
            note = previous.note
            if translation or status or note:
                preserved += 1
        else:
            translation = ""
            status = "todo"
            note = ""
        writer.writerow(
            {
                "id": message.message_id,
                "bank": message.bank,
                "record": message.record,
                "source_en": message.source_text,
                "translation_th": translation,
                "status": status,
                "note": note,
                "source_hash": message.source_hash,
                "control_signature": message.control_signature,
            }
        )
        count += 1
    # utf-8-sig writes an explicit BOM, which avoids mojibake in Excel.
    atomic_write_bytes(csv_path, output.getvalue().encode("utf-8-sig"))
    return CsvRefreshResult(
        path=csv_path,
        row_count=count,
        preserved_count=preserved,
        backup_path=backup_path,
    )


def save_translation_rows(
    rows: Iterable[TranslationRow],
    path: Path | str,
    *,
    create_backup: bool = True,
) -> Path | None:
    """Persist edited rows without changing source identity columns."""

    csv_path = Path(path)
    backup_path: Path | None = None
    if create_backup and csv_path.exists():
        backup_root = csv_path.parent / ".hm-btn" / "backups"
        backup_root.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_path = backup_root / f"{csv_path.stem}.{stamp}{csv_path.suffix}"
        shutil.copy2(csv_path, backup_path)

    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        writer.writerow(
            {
                "id": row.message_id,
                "bank": row.bank,
                "record": row.record,
                "source_en": row.source_en,
                "translation_th": row.translation_th,
                "status": row.status,
                "note": row.note,
                "source_hash": row.source_hash,
                "control_signature": row.control_signature,
            }
        )
    atomic_write_bytes(csv_path, output.getvalue().encode("utf-8-sig"))
    return backup_path
