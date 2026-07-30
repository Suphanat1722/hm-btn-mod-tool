from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .csvio import TranslationRow
from .profile import BASE_GLYPH_SLOTS, MARK_GLYPH_SLOTS, MESSAGE_TOKEN_CAPACITY
from .text import (
    Message,
    TextAtom,
    chars_required,
    control_signature,
    encode_atoms,
    encoded_token_count,
    is_unicode_mark,
    parse_markup,
    raw_glyph_tokens_required,
    wrap_atoms,
)


@dataclass(frozen=True)
class ValidationIssue:
    severity: str
    message: str
    message_id: str = ""


@dataclass(frozen=True)
class PreparedMessage:
    source: Message
    translation: TranslationRow
    tokens: tuple[int, ...]
    used_translation: bool


@dataclass(frozen=True)
class TranslationUsage:
    required_tokens: int
    capacity_tokens: int

    @property
    def excess_tokens(self) -> int:
        return max(0, self.required_tokens - self.capacity_tokens)


@dataclass(frozen=True)
class TranslationPlan:
    messages: tuple[PreparedMessage, ...]
    glyph_map: dict[str, int]
    issues: tuple[ValidationIssue, ...]
    translated_count: int
    usage_by_id: dict[str, TranslationUsage]

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(issue for issue in self.issues if issue.severity == "warning")


def _capacity_error_message(usage: TranslationUsage) -> str:
    if usage.capacity_tokens == MESSAGE_TOKEN_CAPACITY:
        return (
            f"message needs {usage.required_tokens} tokens including FFFF; "
            f"capacity is {MESSAGE_TOKEN_CAPACITY}; exceeds the 0x800-byte area by "
            f"{usage.excess_tokens} tokens ({usage.excess_tokens * 2} bytes)"
        )
    return (
        f"text needs {usage.required_tokens} tokens including FFFF; "
        f"slot capacity is {usage.capacity_tokens}; exceeds the allocated slot "
        f"by {usage.excess_tokens} tokens ({usage.excess_tokens * 2} bytes)"
    )


def prepare_translation(
    messages: Sequence[Message],
    rows: Sequence[TranslationRow],
    wrap_columns: int = 30,
) -> TranslationPlan:
    issues: list[ValidationIssue] = []
    row_by_id = {row.message_id: row for row in rows}
    message_ids = {message.message_id for message in messages}
    for extra in sorted(set(row_by_id) - message_ids):
        issues.append(
            ValidationIssue("error", "CSV contains an unknown message id", extra)
        )

    atoms_by_id: dict[str, list[TextAtom]] = {}
    translated_by_id: dict[str, bool] = {}
    usage_by_id: dict[str, TranslationUsage] = {}
    required_chars: set[str] = set()
    required_raw_tokens: set[int] = set()

    for message in messages:
        row = row_by_id.get(message.message_id)
        if row is None:
            issues.append(
                ValidationIssue("error", "CSV row is missing", message.message_id)
            )
            continue
        if row.bank != message.bank or row.record != message.record:
            issues.append(
                ValidationIssue(
                    "error",
                    "bank/record does not match the stable message id",
                    message.message_id,
                )
            )
        if row.source_hash != message.source_hash:
            issues.append(
                ValidationIssue(
                    "error",
                    "source_hash differs from the selected original ROM",
                    message.message_id,
                )
            )
        if row.source_en != message.source_text:
            issues.append(
                ValidationIssue(
                    "error",
                    "source_en was edited; refresh the CSV from the original ROM",
                    message.message_id,
                )
            )
        if row.control_signature != message.control_signature:
            issues.append(
                ValidationIssue(
                    "error",
                    "control_signature differs from the selected original ROM",
                    message.message_id,
                )
            )
        used_translation = bool(row.translation_th.strip())
        if not used_translation:
            # A blank translation means "use the original English record".
            # Keep its tokens verbatim: decoding and re-encoding could otherwise
            # replace contraction ligatures or one of the duplicate punctuation
            # glyphs with a different, visually equivalent token.
            translated_by_id[message.message_id] = False
            required_raw_tokens.update(
                token for token in message.tokens if token in BASE_GLYPH_SLOTS
            )
            continue
        text = row.translation_th
        try:
            atoms = parse_markup(text)
        except Exception as exc:
            issues.append(ValidationIssue("error", str(exc), message.message_id))
            continue
        if used_translation:
            actual_signature = control_signature(
                [int(atom.value) for atom in atoms if atom.kind == "raw"]
            )
            if actual_signature != message.control_signature:
                issues.append(
                    ValidationIssue(
                        "error",
                        "structural control tokens differ from source; "
                        f"expected [{message.control_signature}], "
                        f"received [{actual_signature}]",
                        message.message_id,
                    )
                )
            atoms = wrap_atoms(atoms, wrap_columns)
        atoms_by_id[message.message_id] = atoms
        translated_by_id[message.message_id] = True
        usage = TranslationUsage(
            required_tokens=encoded_token_count(atoms) + 1,
            capacity_tokens=message.token_capacity,
        )
        usage_by_id[message.message_id] = usage
        if usage.excess_tokens:
            issues.append(
                ValidationIssue(
                    "error",
                    _capacity_error_message(usage),
                    message.message_id,
                )
            )
        if ";" in text:
            issues.append(
                ValidationIssue(
                    "warning",
                    "semicolon uses the colon glyph so the complete Thai "
                    "alphabet fits in the game font",
                    message.message_id,
                )
            )
        required_chars.update(chars_required(atoms))
        required_raw_tokens.update(raw_glyph_tokens_required(atoms))

    marks = sorted(
        (character for character in required_chars if is_unicode_mark(character)),
        key=ord,
    )
    bases = sorted(
        (character for character in required_chars if not is_unicode_mark(character)),
        key=ord,
    )
    glyph_map: dict[str, int] = {}
    if len(marks) > len(MARK_GLYPH_SLOTS):
        overflow = " ".join(
            f"{character}(U+{ord(character):04X})"
            for character in marks[len(MARK_GLYPH_SLOTS) :]
        )
        issues.append(
            ValidationIssue(
                "error",
                f"translation needs {len(marks)} combining marks but only "
                f"{len(MARK_GLYPH_SLOTS)} zero-width slots exist: {overflow}",
            )
        )
    else:
        glyph_map.update(zip(marks, MARK_GLYPH_SLOTS, strict=False))

    available_base_slots = [
        token for token in BASE_GLYPH_SLOTS if token not in required_raw_tokens
    ]
    if len(bases) > len(available_base_slots):
        overflow = " ".join(
            f"{character}(U+{ord(character):04X})"
            for character in bases[len(available_base_slots) :]
        )
        issues.append(
            ValidationIssue(
                "error",
                f"translation needs {len(bases)} spacing glyphs but only "
                f"{len(available_base_slots)} safe slots remain; original or "
                f"untranslated text reserves {len(required_raw_tokens)} glyph "
                f"slots: {overflow}",
            )
        )
    else:
        glyph_map.update(zip(bases, available_base_slots, strict=False))

    prepared: list[PreparedMessage] = []
    if not any(issue.severity == "error" and not issue.message_id for issue in issues):
        for message in messages:
            row = row_by_id.get(message.message_id)
            if row is None:
                continue
            used_translation = translated_by_id.get(message.message_id, False)
            if not used_translation:
                prepared.append(
                    PreparedMessage(
                        source=message,
                        translation=row,
                        tokens=message.tokens,
                        used_translation=False,
                    )
                )
                continue
            atoms = atoms_by_id.get(message.message_id)
            if atoms is None:
                continue
            usage = usage_by_id.get(message.message_id)
            if usage is not None and usage.excess_tokens:
                continue
            try:
                tokens = encode_atoms(
                    atoms,
                    glyph_map,
                    token_capacity=message.token_capacity,
                )
            except Exception as exc:
                issues.append(ValidationIssue("error", str(exc), message.message_id))
                continue
            prepared.append(
                PreparedMessage(
                    source=message,
                    translation=row,
                    tokens=tokens,
                    used_translation=True,
                )
            )

    return TranslationPlan(
        messages=tuple(prepared),
        glyph_map=glyph_map,
        issues=tuple(issues),
        translated_count=sum(translated_by_id.values()),
        usage_by_id=usage_by_id,
    )
