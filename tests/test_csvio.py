from __future__ import annotations

from dataclasses import replace

from hm_btn_tool.csvio import (
    load_translation_csv,
    save_translation_rows,
    write_translation_csv,
)
from hm_btn_tool.text import Message, token_hash


def message(source: str = "Hello") -> Message:
    tokens = (7, 0x24, 0x2B, 0x2B, 0x2E)
    return Message(
        "m0_0000",
        0,
        0,
        tokens,
        source,
        token_hash(tokens),
        "",
    )


def test_csv_has_bom_and_refresh_preserves_editable_columns(tmp_path) -> None:
    path = tmp_path / "translation.csv"
    first = write_translation_csv([message()], path)
    assert first.row_count == 1
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    row = load_translation_csv(path)[0]
    edited = replace(row, translation_th="สวัสดี", status="draft", note="ตรวจแล้ว")
    # Use the production writer shape to avoid relying on a spreadsheet program.
    import csv

    from hm_btn_tool.csvio import CSV_COLUMNS

    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerow(
            {
                "id": edited.message_id,
                "bank": edited.bank,
                "record": edited.record,
                "source_en": edited.source_en,
                "translation_th": edited.translation_th,
                "status": edited.status,
                "note": edited.note,
                "source_hash": edited.source_hash,
                "control_signature": edited.control_signature,
            }
        )

    refreshed = write_translation_csv([message("Changed source")], path, refresh=True)
    actual = load_translation_csv(path)[0]
    assert refreshed.backup_path and refreshed.backup_path.is_file()
    assert refreshed.preserved_count == 1
    assert actual.source_en == "Changed source"
    assert actual.translation_th == "สวัสดี"
    assert actual.status == "draft"
    assert actual.note == "ตรวจแล้ว"


def test_editor_save_is_atomic_and_creates_workspace_backup(tmp_path) -> None:
    path = tmp_path / "translation.csv"
    write_translation_csv([message()], path)
    row = replace(
        load_translation_csv(path)[0],
        translation_th="ทดสอบ",
        status="draft",
    )
    backup = save_translation_rows([row], path)
    loaded = load_translation_csv(path)[0]
    assert backup is not None and backup.is_file()
    assert backup.parent == tmp_path / ".hm-btn" / "backups"
    assert loaded.translation_th == "ทดสอบ"
    assert loaded.status == "draft"
