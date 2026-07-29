from __future__ import annotations

import csv

import pytest

from hm_btn_tool.archive import inspect_game_layout
from hm_btn_tool.disc import RawMode2Disc
from hm_btn_tool.service import extract_text_csv
from hm_btn_tool.system_text import (
    SYSTEM_TEXT_TOTAL,
    encode_system_slot,
    iter_all_messages,
    iter_system_messages,
    parse_system_slot,
)


def test_system_slot_round_trip_preserves_capacity_boundary() -> None:
    encoded = encode_system_slot((0x07, 0x24), token_capacity=3)
    assert parse_system_slot(encoded, 3, "test") == (0x07, 0x24)


@pytest.mark.rom
def test_supported_rom_system_text_profile(rom_path, tmp_path) -> None:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect()
    layout = inspect_game_layout(disc, inspection.files)
    system_messages = list(iter_system_messages(disc, layout))
    all_messages = list(iter_all_messages(disc, layout))

    assert len(system_messages) == SYSTEM_TEXT_TOTAL == 433
    assert len(all_messages) == 6011 + SYSTEM_TEXT_TOTAL
    by_id = {message.message_id: message for message in system_messages}
    assert "Sleep without making" in by_id["slus_00044222"].source_text
    assert "There is a hole" in by_id["a11_00070322"].source_text
    assert by_id["a11_00070198"].source_text == "Mary"
    assert by_id["a11_000701a4"].source_text == "Popuri"
    assert by_id["slus_00044222"].source_kind == "executable"
    assert by_id["a23_00003a40"].source_kind == "archive"

    csv_path = tmp_path / "translation.csv"
    result = extract_text_csv(rom_path, csv_path)
    assert result.row_count == 6444
    with csv_path.open(encoding="utf-8-sig", newline="") as stream:
        rows = {row["id"]: row for row in csv.DictReader(stream)}
    assert rows["slus_00044222"]["bank"] == "-1"
    assert rows["a11_00070322"]["record"] == str(0x70322)
