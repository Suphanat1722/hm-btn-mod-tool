from __future__ import annotations

import struct

from hm_btn_tool.csvio import TranslationRow
from hm_btn_tool.profile import (
    BASE_GLYPH_SLOTS,
    MESSAGE_RECORD_SIZE,
    MESSAGE_TEXT_OFFSET,
)
from hm_btn_tool.text import (
    TOKEN_END,
    TOKEN_NEWLINE,
    Message,
    control_signature,
    encode_atoms,
    parse_markup,
    parse_record_tokens,
    rebuild_record,
    token_hash,
    wrap_atoms,
)
from hm_btn_tool.translation import prepare_translation


def make_message(tokens: tuple[int, ...] = ()) -> Message:
    return Message(
        message_id="m0_0000",
        bank=0,
        record=0,
        tokens=tokens,
        source_text="",
        source_hash=token_hash(tokens),
        control_signature=control_signature(tokens),
    )


def make_row(message: Message, translation: str) -> TranslationRow:
    return TranslationRow(
        message_id=message.message_id,
        bank=message.bank,
        record=message.record,
        source_en=message.source_text,
        translation_th=translation,
        status="draft" if translation else "todo",
        note="",
        source_hash=message.source_hash,
        control_signature=message.control_signature,
    )


def test_record_round_trip_preserves_every_byte() -> None:
    record = bytearray([0xA5] * MESSAGE_RECORD_SIZE)
    tokens = (0x50, 0x0FFD, 0x6C, TOKEN_NEWLINE, 0x1234)
    struct.pack_into(
        f"<{len(tokens) + 1}H",
        record,
        MESSAGE_TEXT_OFFSET,
        *tokens,
        TOKEN_END,
    )
    parsed = parse_record_tokens(bytes(record), 0, 0)
    assert parsed == tokens
    assert rebuild_record(bytes(record), parsed) == bytes(record)


def test_blank_translation_keeps_original_tokens_verbatim() -> None:
    message = make_message((0x50, 0x6C, 0x8C))
    plan = prepare_translation([message], [make_row(message, "")])
    assert not plan.errors
    assert plan.messages[0].tokens == message.tokens
    assert not plan.messages[0].used_translation


def test_thai_combining_mark_is_encoded_before_base() -> None:
    message = make_message()
    plan = prepare_translation([message], [make_row(message, "ก้")])
    assert not plan.errors
    assert plan.glyph_map["้"] >= 0x93
    assert plan.glyph_map["ก"] < 0x93
    assert plan.messages[0].tokens == (
        plan.glyph_map["้"],
        plan.glyph_map["ก"],
    )


def test_translated_semicolon_reuses_colon_glyph_with_warning() -> None:
    message = make_message()
    plan = prepare_translation([message], [make_row(message, ";ก")])
    assert not plan.errors
    assert plan.messages[0].tokens[0] == 0x66
    assert any("semicolon uses the colon glyph" in issue.message for issue in plan.warnings)


def test_capacity_errors_are_reported_even_when_font_slots_overflow() -> None:
    message = Message(
        **{
            **make_message().__dict__,
            "token_capacity": 2,
        }
    )
    translation = "".join(chr(0x4E00 + index) for index in range(86))
    plan = prepare_translation([message], [make_row(message, translation)])
    assert any(not issue.message_id for issue in plan.errors)
    assert any(
        issue.message_id == message.message_id and "slot capacity is 2" in issue.message
        for issue in plan.errors
    )


def test_wrap_does_not_split_a_thai_cluster() -> None:
    atoms = wrap_atoms(parse_markup("กา กา"), 2)
    tokens = encode_atoms(atoms, {"ก": 0x4A, "า": 0x4B})
    assert tokens == (0x4A, 0x4B, TOKEN_NEWLINE, 0x4A, 0x4B)


def test_double_braces_encode_literal_braces() -> None:
    atoms = parse_markup("{{test}}")
    tokens = encode_atoms(atoms, {"{": 0x4A, "}": 0x4B})
    assert tokens[0] == 0x4A
    assert tokens[-1] == 0x4B


def test_structural_control_tokens_must_match() -> None:
    message = make_message((0x0FF7,))
    row = make_row(message, "ทดสอบ")
    plan = prepare_translation([message], [row])
    assert any(
        "structural control tokens differ" in issue.message for issue in plan.errors
    )


def test_message_overflow_reports_tokens_and_bytes_without_truncating() -> None:
    message = make_message()
    plan = prepare_translation(
        [message],
        [make_row(message, "ก" * 1024)],
        wrap_columns=0,
    )
    assert len(plan.messages) == 0
    assert any(
        "exceeds the 0x800-byte area by 1 tokens (2 bytes)" in issue.message
        for issue in plan.errors
    )


def test_system_text_overflow_uses_its_in_place_slot_capacity() -> None:
    message = make_message()
    message = Message(
        message_id="slus_00044222",
        bank=-1,
        record=0x44222,
        tokens=message.tokens,
        source_text=message.source_text,
        source_hash=message.source_hash,
        control_signature=message.control_signature,
        source_kind="executable",
        source_offset=0x44222,
        token_capacity=5,
    )
    plan = prepare_translation(
        [message],
        [make_row(message, "\u0e01" * 5)],
        wrap_columns=0,
    )
    assert len(plan.messages) == 0
    assert any(
        "slot capacity is 5" in issue.message
        and "exceeds the allocated slot by 1 tokens (2 bytes)" in issue.message
        for issue in plan.errors
    )


def test_dynamic_slots_preserve_all_latin_letters_and_digits() -> None:
    protected = set(range(0x00, 0x1A)) | set(range(0x20, 0x3A)) | set(range(0x40, 0x4A))
    assert protected.isdisjoint(BASE_GLYPH_SLOTS)


def test_full_thai_base_set_fits_while_preserving_used_icons() -> None:
    thai_bases = (
        "\u0e01\u0e02\u0e04\u0e06\u0e07\u0e08\u0e09\u0e0a\u0e0b"
        "\u0e0d\u0e0e\u0e0f\u0e10\u0e11\u0e12\u0e13\u0e14\u0e15"
        "\u0e16\u0e17\u0e18\u0e19\u0e1a\u0e1b\u0e1c\u0e1d\u0e1e"
        "\u0e1f\u0e20\u0e21\u0e22\u0e23\u0e24\u0e25\u0e27\u0e28"
        "\u0e29\u0e2a\u0e2b\u0e2c\u0e2d\u0e2e\u0e2f\u0e30\u0e32"
        "\u0e33\u0e40\u0e41\u0e42\u0e43\u0e44\u0e46"
    )
    used_icons = (
        "{006D}{006E}{006F}{0070}{0074}{0075}{0077}{0082}{0083}{0084}{0085}{0086}{0087}"
    )
    used_punctuation = "?!\u2022:+-()/&.\u2026"
    message = make_message()
    row = make_row(message, thai_bases + used_icons + used_punctuation)

    plan = prepare_translation([message], [row], wrap_columns=0)

    assert not plan.errors
    assert set(thai_bases) <= set(plan.glyph_map)
    reserved_tokens = {
        0x62,
        0x63,
        0x65,
        0x66,
        0x68,
        0x69,
        0x6A,
        0x6B,
        0x6D,
        0x6E,
        0x6F,
        0x70,
        0x71,
        0x74,
        0x75,
        0x76,
        0x77,
        0x7F,
        0x80,
        0x82,
        0x83,
        0x84,
        0x85,
        0x86,
        0x87,
    }
    assert reserved_tokens.isdisjoint(plan.glyph_map.values())
