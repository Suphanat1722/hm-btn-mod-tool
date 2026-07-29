from __future__ import annotations

import os
import shutil
import struct
import tempfile
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from .archive import GameLayout, inspect_game_layout
from .csvio import TranslationRow, load_translation_csv
from .disc import RawMode2Disc
from .domain import LogicalPatch, PatchSet
from .ecc import repair_mode2_form1_sector, verify_mode2_form1_sector
from .errors import (
    BuildError,
    FontBuildError,
    OperationCancelled,
    TranslationValidationError,
)
from .executable import apply_zero_width_patch
from .font import FontBuildResult, FontProfile, patch_font_atlas, save_preview
from .graphics import PreparedGraphicOverride, prepare_graphic_overrides
from .profile import (
    EXECUTABLE_NAME,
    FONT_CONTAINER_SIZE,
    MESSAGE_RECORD_SIZE,
    MESSAGE_TEXT_OFFSET,
    ROM_SHA256,
    SECTOR_SIZE,
    USER_DATA_OFFSET,
    USER_DATA_SIZE,
    VERSION,
)
from .system_text import (
    encode_system_slot,
    iter_all_messages,
    parse_system_slot,
)
from .text import Message, rebuild_record
from .translation import TranslationPlan, prepare_translation
from .util import atomic_write_json, atomic_write_text, sha256_path
from .vcdiff import apply_vcdiff_patch, create_vcdiff_patch

ProgressCallback = Callable[[str, int, int], None]
CancellationCheck = Callable[[], bool]


@dataclass(frozen=True)
class BuildOptions:
    rom_path: Path
    csv_path: Path
    font_profile: FontProfile
    output_bin: Path
    wrap_columns: int = 30
    create_patch: bool = True
    accept_font_warnings: bool = False
    overwrite: bool = False
    graphics_manifest_path: Path | None = None
    graphics_overrides_path: Path | None = None


@dataclass(frozen=True)
class BuildResult:
    bin_path: Path
    cue_path: Path
    patch_path: Path | None
    report_path: Path
    source_sha256: str
    output_sha256: str
    translated_count: int
    changed_sector_count: int
    glyph_map: dict[str, int]
    font_warnings: tuple[str, ...]
    graphics_override_count: int


def validate_project(
    rom_path: Path | str,
    csv_path: Path | str,
    wrap_columns: int = 30,
) -> tuple[
    RawMode2Disc, GameLayout, list[Message], list[TranslationRow], TranslationPlan
]:
    disc = RawMode2Disc(rom_path)
    inspection = disc.inspect(verify_hash=True)
    layout = inspect_game_layout(disc, inspection.files, verify_hashes=True)
    messages = list(iter_all_messages(disc, layout))
    rows = load_translation_csv(csv_path)
    plan = prepare_translation(messages, rows, wrap_columns)
    return disc, layout, messages, rows, plan


def build_mod(
    options: BuildOptions,
    progress: ProgressCallback | None = None,
    is_cancelled: CancellationCheck | None = None,
) -> BuildResult:
    notify = progress or (lambda _stage, _current, _total: None)
    _check_cancelled(is_cancelled)
    output_bin = options.output_bin.resolve()
    source_path = options.rom_path.resolve()
    if output_bin == source_path:
        raise BuildError("output BIN must not overwrite the original ROM")
    related_outputs = _related_output_paths(output_bin)
    output_keys = ["bin", "cue", "report", "preview"]
    if options.create_patch:
        output_keys.append("patch")
    if not options.overwrite:
        existing = [
            related_outputs[key] for key in output_keys if related_outputs[key].exists()
        ]
        if existing:
            raise FileExistsError(
                "output already exists: " + ", ".join(str(path) for path in existing)
            )
    output_bin.parent.mkdir(parents=True, exist_ok=True)

    notify("validate", 0, 1)
    disc, layout, messages, _rows, plan = validate_project(
        options.rom_path,
        options.csv_path,
        options.wrap_columns,
    )
    if plan.errors:
        raise TranslationValidationError(_format_translation_errors(plan))
    if len(plan.messages) != len(messages):
        raise TranslationValidationError(
            "translation plan is incomplete; correct CSV validation errors first"
        )
    notify("validate", 1, 1)
    _check_cancelled(is_cancelled)

    if (options.graphics_manifest_path is None) != (
        options.graphics_overrides_path is None
    ):
        raise BuildError("graphics manifest and overrides must be supplied together")
    graphics_overrides: tuple[PreparedGraphicOverride, ...] = ()
    if (
        options.graphics_manifest_path is not None
        and options.graphics_overrides_path is not None
    ):
        graphics_overrides = prepare_graphic_overrides(
            disc,
            layout,
            options.graphics_manifest_path,
            options.graphics_overrides_path,
        )

    gf_member = layout.members[0]
    gf_prefix = disc.read_logical(
        layout.a_file.lba,
        gf_member.offset,
        FONT_CONTAINER_SIZE,
    )
    font_result = patch_font_atlas(
        gf_prefix,
        plan.glyph_map,
        options.font_profile,
    )
    fatal_font_warnings = [warning for warning in font_result.warnings if warning.fatal]
    if fatal_font_warnings:
        raise FontBuildError(
            "\n".join(warning.message for warning in fatal_font_warnings)
        )
    if font_result.warnings and not options.accept_font_warnings:
        raise FontBuildError(
            "font preview has warnings; review it and use "
            "--accept-font-warnings when satisfied:\n"
            + "\n".join(warning.message for warning in font_result.warnings)
        )

    executable = disc.read_iso_file(layout.executable)
    executable_result = apply_zero_width_patch(
        executable,
        letter_spacing=options.font_profile.letter_spacing,
    )
    final_executable = bytearray(executable_result.data)
    for prepared in plan.messages:
        if (
            prepared.source.source_kind != "executable"
            or prepared.tokens == prepared.source.tokens
        ):
            continue
        encoded = encode_system_slot(
            prepared.tokens,
            prepared.source.token_capacity,
        )
        offset = prepared.source.source_offset
        final_executable[offset : offset + len(encoded)] = encoded
    final_executable_bytes = bytes(final_executable)

    staging_directory = Path(
        tempfile.mkdtemp(prefix=f".{output_bin.stem}-build-", dir=output_bin.parent)
    )
    temporary_bin = staging_directory / output_bin.name
    temporary_patch = (
        staging_directory / related_outputs["patch"].name
        if options.create_patch
        else None
    )
    temporary_verify = staging_directory / ".vcdiff-verify.bin"
    temporary_cue = staging_directory / related_outputs["cue"].name
    temporary_preview = staging_directory / related_outputs["preview"].name
    temporary_report = staging_directory / related_outputs["report"].name
    changed_sectors: set[int] = set()
    patch_path = related_outputs["patch"] if options.create_patch else None
    try:
        _copy_file_cancelable(source_path, temporary_bin, is_cancelled, notify)
        patch_set = PatchSet()
        notify("messages", 0, len(plan.messages))
        for index, prepared in enumerate(plan.messages, start=1):
            _check_cancelled(is_cancelled)
            if prepared.tokens == prepared.source.tokens:
                notify("messages", index, len(plan.messages))
                continue
            if prepared.source.source_kind == "message":
                member = layout.message_members[prepared.source.bank]
                record_offset = (
                    member.offset + prepared.source.record * MESSAGE_RECORD_SIZE
                )
                original_record = disc.read_logical(
                    layout.a_file.lba,
                    record_offset,
                    MESSAGE_RECORD_SIZE,
                )
                rebuilt = rebuild_record(original_record, prepared.tokens)
                # Only the final 0x800-byte text sector can differ.
                text_data = rebuilt[
                    MESSAGE_TEXT_OFFSET : MESSAGE_TEXT_OFFSET + USER_DATA_SIZE
                ]
                patch_set.add(
                    LogicalPatch(
                        feature="text",
                        start_lba=layout.a_file.lba,
                        logical_offset=record_offset + MESSAGE_TEXT_OFFSET,
                        data=text_data,
                        source_label=prepared.source.message_id,
                    )
                )
            elif prepared.source.source_kind == "archive":
                member = layout.members[prepared.source.member_index]
                patch_set.add(
                    LogicalPatch(
                        feature="system-text",
                        start_lba=layout.a_file.lba,
                        logical_offset=member.offset
                        + prepared.source.source_offset,
                        data=encode_system_slot(
                            prepared.tokens,
                            prepared.source.token_capacity,
                        ),
                        source_label=prepared.source.message_id,
                    )
                )
            elif prepared.source.source_kind != "executable":
                raise BuildError(
                    f"unknown text source kind: {prepared.source.source_kind}"
                )
            notify("messages", index, len(plan.messages))

        notify("font", 0, 1)
        _check_cancelled(is_cancelled)
        patch_set.add(
            LogicalPatch(
                feature="font",
                start_lba=layout.a_file.lba,
                logical_offset=gf_member.offset,
                data=font_result.gf_prefix,
                source_label="font atlas",
            )
        )
        notify("font", 1, 1)

        notify("graphics", 0, len(graphics_overrides))
        for index, prepared_graphic in enumerate(graphics_overrides, start=1):
            _check_cancelled(is_cancelled)
            member = layout.members[prepared_graphic.asset.archive_member_index]
            patch_set.add(
                LogicalPatch(
                    feature="graphics",
                    start_lba=layout.a_file.lba,
                    logical_offset=(
                        member.offset + prepared_graphic.asset.record_offset
                    ),
                    data=prepared_graphic.patch_data,
                    source_label=prepared_graphic.asset.asset_id,
                )
            )
            notify("graphics", index, len(graphics_overrides))

        notify("executable", 0, 1)
        _check_cancelled(is_cancelled)
        patch_set.add(
            LogicalPatch(
                feature="executable",
                start_lba=layout.executable.lba,
                logical_offset=0,
                data=final_executable_bytes,
                source_label=EXECUTABLE_NAME,
            )
        )
        notify("executable", 1, 1)

        notify("write-patches", 0, len(patch_set.operations))
        for index, operation in enumerate(patch_set.operations, start=1):
            _check_cancelled(is_cancelled)
            changed_sectors.update(
                patch_logical_bytes(
                    temporary_bin,
                    operation.start_lba,
                    operation.logical_offset,
                    operation.data,
                )
            )
            notify("write-patches", index, len(patch_set.operations))

        notify("verify", 0, 3)
        _check_cancelled(is_cancelled)
        _verify_changed_sectors(temporary_bin, changed_sectors)
        notify("verify", 1, 3)
        _check_cancelled(is_cancelled)
        _verify_built_content(
            temporary_bin,
            layout,
            plan,
            font_result,
            final_executable_bytes,
            graphics_overrides,
        )
        notify("verify", 2, 3)
        _check_cancelled(is_cancelled)
        output_sha256 = sha256_path(temporary_bin)
        notify("verify", 3, 3)

        if options.create_patch:
            _check_cancelled(is_cancelled)
            assert temporary_patch is not None
            raw_ranges = [
                (sector * SECTOR_SIZE, (sector + 1) * SECTOR_SIZE)
                for sector in sorted(changed_sectors)
            ]
            notify("patch", 0, 2)
            create_vcdiff_patch(
                source_path,
                temporary_bin,
                temporary_patch,
                raw_ranges,
            )
            _check_cancelled(is_cancelled)
            apply_vcdiff_patch(source_path, temporary_patch, temporary_verify)
            if sha256_path(temporary_verify) != output_sha256:
                raise BuildError("VCDIFF round-trip output hash does not match")
            temporary_verify.unlink()
            notify("patch", 2, 2)

        cue_path = related_outputs["cue"]
        cue_text = (
            f'FILE "{output_bin.name}" BINARY\r\n'
            "  TRACK 01 MODE2/2352\r\n"
            "    INDEX 01 00:00:00\r\n"
        )
        atomic_write_text(temporary_cue, cue_text, encoding="ascii")
        preview_path = related_outputs["preview"]
        save_preview(temporary_preview, font_result.atlas_raw, plan.glyph_map)

        report_path = related_outputs["report"]
        report = {
            "tool": "HM BTN Mod Tool",
            "schema_version": 2,
            "tool_version": VERSION,
            "game_profile": "hm-btn-usa",
            "source_rom": str(source_path),
            "source_sha256": ROM_SHA256,
            "output_bin": str(output_bin),
            "output_sha256": output_sha256,
            "cue": str(cue_path),
            "patch": str(patch_path) if patch_path else None,
            "translated_messages": sum(
                prepared.used_translation
                and prepared.source.source_kind == "message"
                for prepared in plan.messages
            ),
            "total_messages": sum(
                message.source_kind == "message" for message in messages
            ),
            "translated_system_text": sum(
                prepared.used_translation
                and prepared.source.source_kind != "message"
                for prepared in plan.messages
            ),
            "total_system_text": sum(
                message.source_kind != "message" for message in messages
            ),
            "translated_text_entries": plan.translated_count,
            "total_text_entries": len(messages),
            "changed_sector_count": len(changed_sectors),
            "changed_sector_ranges": _sector_ranges(changed_sectors),
            "graphics": {
                "override_count": len(graphics_overrides),
                "assets": [
                    {
                        "asset_id": item.asset.asset_id,
                        "archive_member": item.asset.archive_member,
                        "record_offset": item.asset.record_offset,
                        "old_sha256": item.old_sha256,
                        "new_sha256": item.new_sha256,
                        "packed_size": item.new_packed_size,
                        "capacity": item.asset.capacity,
                        "png": str(item.png_path),
                    }
                    for item in graphics_overrides
                ],
            },
            "glyph_map": {
                f"U+{ord(character):04X} {character}": f"0x{token:02X}"
                for character, token in sorted(
                    plan.glyph_map.items(), key=lambda item: item[1]
                )
            },
            "font": {
                "profile": asdict(options.font_profile),
                "packed_size": font_result.packed_size,
                "warnings": [asdict(warning) for warning in font_result.warnings],
                "preview": str(preview_path),
            },
        }
        atomic_write_json(temporary_report, report)

        # All content, ECC, font data, executable bytes, patch round-trip and
        # auxiliary files have passed before any final output name is exposed.
        commit_pairs = [
            (temporary_cue, cue_path),
            (temporary_preview, preview_path),
            (temporary_report, report_path),
        ]
        if temporary_patch is not None and patch_path is not None:
            commit_pairs.append((temporary_patch, patch_path))
        # Publish the BIN last so its presence signals a completed build.
        commit_pairs.append((temporary_bin, output_bin))
        for staged, final in commit_pairs:
            os.replace(staged, final)

        return BuildResult(
            bin_path=output_bin,
            cue_path=cue_path,
            patch_path=patch_path,
            report_path=report_path,
            source_sha256=ROM_SHA256,
            output_sha256=output_sha256,
            translated_count=plan.translated_count,
            changed_sector_count=len(changed_sectors),
            glyph_map=plan.glyph_map,
            font_warnings=tuple(warning.message for warning in font_result.warnings),
            graphics_override_count=len(graphics_overrides),
        )
    finally:
        shutil.rmtree(staging_directory, ignore_errors=True)


def patch_logical_bytes(
    image_path: Path | str,
    start_lba: int,
    logical_offset: int,
    data: bytes,
) -> set[int]:
    changed: set[int] = set()
    current = 0
    image = Path(image_path)
    with image.open("r+b") as stream:
        while current < len(data):
            absolute_logical = logical_offset + current
            sector_index, within = divmod(absolute_logical, USER_DATA_SIZE)
            take = min(len(data) - current, USER_DATA_SIZE - within)
            lba = start_lba + sector_index
            stream.seek(lba * SECTOR_SIZE)
            sector = bytearray(stream.read(SECTOR_SIZE))
            if len(sector) != SECTOR_SIZE:
                raise BuildError(f"cannot read output sector {lba}")
            begin = USER_DATA_OFFSET + within
            replacement = data[current : current + take]
            if sector[begin : begin + take] != replacement:
                sector[begin : begin + take] = replacement
                repaired = repair_mode2_form1_sector(sector)
                stream.seek(lba * SECTOR_SIZE)
                stream.write(repaired)
                changed.add(lba)
            current += take
    return changed


def _verify_changed_sectors(image: Path, sectors: Iterable[int]) -> None:
    with image.open("rb") as stream:
        for lba in sorted(sectors):
            stream.seek(lba * SECTOR_SIZE)
            sector = stream.read(SECTOR_SIZE)
            if not verify_mode2_form1_sector(sector):
                raise BuildError(f"EDC/ECC verification failed at LBA {lba}")


def _verify_built_content(
    image: Path,
    layout: GameLayout,
    plan: TranslationPlan,
    font_result: FontBuildResult,
    executable: bytes,
    graphics_overrides: Sequence[PreparedGraphicOverride],
) -> None:
    output_disc = RawMode2Disc(image)
    for prepared in plan.messages:
        if prepared.source.source_kind == "message":
            member = layout.message_members[prepared.source.bank]
            offset = (
                member.offset
                + prepared.source.record * MESSAGE_RECORD_SIZE
                + MESSAGE_TEXT_OFFSET
            )
            area = output_disc.read_logical(
                layout.a_file.lba,
                offset,
                USER_DATA_SIZE,
            )
            values = struct.unpack("<1024H", area)
            try:
                end = values.index(0xFFFF)
            except ValueError as exc:
                raise BuildError(
                    f"built message {prepared.source.message_id} has no terminator"
                ) from exc
            actual_tokens = tuple(values[:end])
        elif prepared.source.source_kind == "archive":
            member = layout.members[prepared.source.member_index]
            area = output_disc.read_logical(
                layout.a_file.lba,
                member.offset + prepared.source.source_offset,
                prepared.source.token_capacity * 2,
            )
            actual_tokens = parse_system_slot(
                area,
                prepared.source.token_capacity,
                prepared.source.message_id,
            )
        elif prepared.source.source_kind == "executable":
            actual_tokens = parse_system_slot(
                executable[prepared.source.source_offset :],
                prepared.source.token_capacity,
                prepared.source.message_id,
            )
        else:
            raise BuildError(
                f"unknown text source kind: {prepared.source.source_kind}"
            )
        if actual_tokens != prepared.tokens:
            raise BuildError(
                f"built message {prepared.source.message_id} does not match input"
            )
    gf_actual = output_disc.read_logical(
        layout.a_file.lba,
        layout.members[0].offset,
        FONT_CONTAINER_SIZE,
    )
    if gf_actual != font_result.gf_prefix:
        raise BuildError("built gf.bin font prefix does not match")
    for prepared in graphics_overrides:
        member = layout.members[prepared.asset.archive_member_index]
        actual = output_disc.read_logical(
            layout.a_file.lba,
            member.offset + prepared.asset.record_offset,
            len(prepared.patch_data),
        )
        if actual != prepared.patch_data:
            raise BuildError(
                f"built graphics asset does not match: {prepared.asset.asset_id}"
            )
    exe_actual = output_disc.read_logical(
        layout.executable.lba,
        0,
        len(executable),
    )
    if exe_actual != executable:
        raise BuildError("built executable patch does not match")


def _related_output_paths(output_bin: Path) -> dict[str, Path]:
    stem = output_bin.with_suffix("")
    return {
        "bin": output_bin,
        "cue": output_bin.with_suffix(".cue"),
        "patch": output_bin.with_suffix(".xdelta"),
        "report": stem.with_name(stem.name + "-build-report.json"),
        "preview": stem.with_name(stem.name + "-font-preview.png"),
    }


def _sector_ranges(sectors: Iterable[int]) -> list[list[int]]:
    ordered = sorted(set(sectors))
    if not ordered:
        return []
    result: list[list[int]] = [[ordered[0], ordered[0]]]
    for sector in ordered[1:]:
        if sector == result[-1][1] + 1:
            result[-1][1] = sector
        else:
            result.append([sector, sector])
    return result


def _format_translation_errors(plan: TranslationPlan) -> str:
    lines = []
    for issue in plan.errors[:50]:
        prefix = f"{issue.message_id}: " if issue.message_id else ""
        lines.append(prefix + issue.message)
    if len(plan.errors) > 50:
        lines.append(f"...and {len(plan.errors) - 50} more errors")
    return "\n".join(lines)


def _check_cancelled(is_cancelled: CancellationCheck | None) -> None:
    if is_cancelled is not None and is_cancelled():
        raise OperationCancelled("operation cancelled")


def _copy_file_cancelable(
    source: Path,
    destination: Path,
    is_cancelled: CancellationCheck | None,
    progress: ProgressCallback,
) -> None:
    total = source.stat().st_size
    current = 0
    chunk_size = 8 * 1024 * 1024
    progress("copy-rom", 0, total)
    with source.open("rb") as reader, destination.open("wb") as writer:
        while True:
            _check_cancelled(is_cancelled)
            block = reader.read(chunk_size)
            if not block:
                break
            writer.write(block)
            current += len(block)
            progress("copy-rom", current, total)
