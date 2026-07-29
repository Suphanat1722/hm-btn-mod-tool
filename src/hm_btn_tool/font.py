from __future__ import annotations

import json
import os
import struct
import tempfile
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .codecs.signed_rle import signed_rle_decode, signed_rle_encode
from .errors import FontBuildError, FormatError
from .profile import (
    FONT_CONTAINER_SIZE,
    FONT_HEIGHT_PIXELS,
    FONT_PALETTE_INDEX,
    FONT_VRAM_X,
    FONT_VRAM_Y,
    FONT_WIDTH_PIXELS,
    FONT_WIDTH_WORDS,
    GLYPH_COLUMNS,
    GLYPH_COUNT,
    GLYPH_HEIGHT,
    GLYPH_WIDTH,
)
from .util import atomic_write_json


@dataclass
class FontProfile:
    source_path: str = ""
    font_size: int = 12
    baseline: int = 10
    x_offset: int = 0
    y_offset: int = 0
    threshold: int = 128
    stroke_width: int = 0
    letter_spacing: int = 0
    palette_index: int = FONT_PALETTE_INDEX
    per_glyph_offsets: dict[str, list[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.font_size <= 0:
            raise FontBuildError("font_size must be positive")
        if not 0 <= self.threshold <= 255:
            raise FontBuildError("threshold must be in the range 0..255")
        if not 0 <= self.stroke_width <= 8:
            raise FontBuildError("stroke_width must be in the range 0..8")
        if not -4 <= self.letter_spacing <= 4:
            raise FontBuildError("letter_spacing must be in the range -4..4")
        if not 1 <= self.palette_index <= 15:
            raise FontBuildError("palette_index must be in the range 1..15")

    @classmethod
    def load(cls, path: Path | str) -> FontProfile:
        profile_path = Path(path)
        try:
            raw = json.loads(profile_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FontBuildError(f"cannot read font profile: {profile_path}") from exc
        allowed = {item.name for item in cls.__dataclass_fields__.values()}
        unknown = sorted(set(raw) - allowed)
        if unknown:
            raise FontBuildError("unknown font profile fields: " + ", ".join(unknown))
        return cls(**raw)

    def save(self, path: Path | str) -> None:
        atomic_write_json(Path(path), asdict(self))


@dataclass(frozen=True)
class FontWarning:
    code: str
    character: str
    message: str
    fatal: bool = False


@dataclass(frozen=True)
class GlyphBitmap:
    character: str
    pixels: tuple[tuple[bool, ...], ...]


@dataclass(frozen=True)
class FontRecord:
    offset: int
    packed_size: int
    x: int
    y: int
    width_words: int
    height: int

    @property
    def data_offset(self) -> int:
        return self.offset + 12

    @property
    def end_offset(self) -> int:
        return self.data_offset + self.packed_size

    @property
    def raw_size(self) -> int:
        return self.width_words * 2 * self.height


@dataclass(frozen=True)
class FontBuildResult:
    gf_prefix: bytes
    atlas_raw: bytes
    record: FontRecord
    packed_size: int
    warnings: tuple[FontWarning, ...]
    glyph_count: int


@dataclass(frozen=True)
class BdfGlyph:
    encoding: int
    width: int
    height: int
    x_offset: int
    y_offset: int
    advance_x: int
    bitmap_rows: tuple[int, ...]
    bitmap_bits: int


def locate_font_record(gf_prefix: bytes) -> FontRecord:
    if len(gf_prefix) < FONT_CONTAINER_SIZE:
        raise FormatError("gf.bin prefix is smaller than one 0x2000 record")
    for offset in range(0, FONT_CONTAINER_SIZE - 12, 2):
        packed_size = struct.unpack_from("<I", gf_prefix, offset)[0]
        x, y, width_words, height = struct.unpack_from("<4H", gf_prefix, offset + 4)
        if (
            x != FONT_VRAM_X
            or y != FONT_VRAM_Y
            or width_words != FONT_WIDTH_WORDS
            or height != FONT_HEIGHT_PIXELS
        ):
            continue
        if packed_size <= 0 or offset + 12 + packed_size > FONT_CONTAINER_SIZE:
            continue
        record = FontRecord(
            offset=offset,
            packed_size=packed_size,
            x=x,
            y=y,
            width_words=width_words,
            height=height,
        )
        raw, consumed = signed_rle_decode(
            gf_prefix[record.data_offset : record.end_offset],
            record.raw_size,
        )
        if consumed == packed_size and len(raw) == record.raw_size:
            return record
    raise FormatError("the 128x120 font atlas record was not found in gf.bin")


def decode_font_atlas(gf_prefix: bytes) -> tuple[FontRecord, bytes]:
    record = locate_font_record(gf_prefix)
    raw, consumed = signed_rle_decode(
        gf_prefix[record.data_offset : record.end_offset],
        record.raw_size,
    )
    if consumed != record.packed_size:
        raise FormatError("font atlas RLE length does not match its record")
    return record, raw


def patch_font_atlas(
    gf_prefix: bytes,
    glyph_map: Mapping[str, int],
    profile: FontProfile,
) -> FontBuildResult:
    record, original_raw = decode_font_atlas(gf_prefix)
    bitmaps, warnings = render_glyphs(glyph_map.keys(), profile)
    atlas = bytearray(original_raw)
    for character, token in glyph_map.items():
        if token < 0 or token >= GLYPH_COUNT:
            raise FontBuildError(f"glyph token 0x{token:02X} is outside the atlas")
        bitmap = bitmaps[character]
        _clear_glyph(atlas, token)
        _write_glyph(
            atlas,
            token,
            bitmap,
            profile.palette_index,
        )
    packed = signed_rle_encode(bytes(atlas))
    # The font is the final subrecord in the 0x2000 container. Recompression
    # may grow, but it must never cross that fixed boundary.
    if record.data_offset + len(packed) > FONT_CONTAINER_SIZE:
        raise FontBuildError(
            f"compressed font needs {len(packed)} bytes; only "
            f"{FONT_CONTAINER_SIZE - record.data_offset} are available"
        )
    decoded_again, used = signed_rle_decode(packed, len(atlas))
    if used != len(packed) or decoded_again != bytes(atlas):
        raise FontBuildError("font RLE round-trip verification failed")
    result = bytearray(gf_prefix[:FONT_CONTAINER_SIZE])
    struct.pack_into("<I", result, record.offset, len(packed))
    result[record.data_offset : record.data_offset + len(packed)] = packed
    if len(packed) < record.packed_size:
        result[
            record.data_offset + len(packed) : record.data_offset + record.packed_size
        ] = b"\x00" * (record.packed_size - len(packed))
    return FontBuildResult(
        gf_prefix=bytes(result),
        atlas_raw=bytes(atlas),
        record=record,
        packed_size=len(packed),
        warnings=tuple(warnings),
        glyph_count=len(glyph_map),
    )


def parse_bdf(path: Path | str) -> dict[str, BdfGlyph]:
    bdf_path = Path(path)
    try:
        lines = bdf_path.read_text(encoding="ascii", errors="replace").splitlines()
    except OSError as exc:
        raise FontBuildError(f"cannot read BDF font: {bdf_path}") from exc
    result: dict[str, BdfGlyph] = {}
    index = 0
    while index < len(lines):
        if not lines[index].startswith("STARTCHAR"):
            index += 1
            continue
        encoding: int | None = None
        bbx: tuple[int, int, int, int] | None = None
        advance_x: int | None = None
        rows: list[int] = []
        bits = 0
        index += 1
        in_bitmap = False
        while index < len(lines) and lines[index] != "ENDCHAR":
            line = lines[index].strip()
            if line.startswith("ENCODING "):
                encoding = int(line.split()[1])
            elif line.startswith("DWIDTH "):
                advance_x = int(line.split()[1])
            elif line.startswith("BBX "):
                values = [int(item) for item in line.split()[1:5]]
                bbx = tuple(values)  # type: ignore[assignment]
                bits = ((values[0] + 7) // 8) * 8
            elif line == "BITMAP":
                in_bitmap = True
            elif in_bitmap and line:
                try:
                    rows.append(int(line, 16))
                except ValueError as exc:
                    raise FontBuildError(f"invalid BDF bitmap row: {line}") from exc
            index += 1
        if encoding is not None and bbx is not None:
            width, height, x_offset, y_offset = bbx
            if len(rows) < height:
                rows.extend([0] * (height - len(rows)))
            character = _bdf_encoding_to_char(encoding)
            if character is not None:
                result[character] = BdfGlyph(
                    encoding=encoding,
                    width=width,
                    height=height,
                    x_offset=x_offset,
                    y_offset=y_offset,
                    advance_x=width if advance_x is None else advance_x,
                    bitmap_rows=tuple(rows[:height]),
                    bitmap_bits=bits,
                )
        index += 1
    if not result:
        raise FontBuildError("BDF font contains no usable encoded glyphs")
    return result


def render_glyphs(
    characters: Iterable[str],
    profile: FontProfile,
) -> tuple[dict[str, GlyphBitmap], list[FontWarning]]:
    source = Path(profile.source_path)
    if not source.is_file():
        raise FontBuildError(f"font file does not exist: {source}")
    unique = sorted(set(characters), key=ord)
    if source.suffix.lower() == ".bdf":
        return _render_bdf_glyphs(unique, profile, parse_bdf(source))
    return _render_truetype_glyphs(unique, profile, source)


def save_preview(
    path: Path | str,
    atlas_raw: bytes,
    glyph_map: Mapping[str, int],
    scale: int = 4,
) -> None:
    output_path = Path(path)
    atlas = atlas_image(atlas_raw)
    cell_width = GLYPH_WIDTH * scale
    cell_height = GLYPH_HEIGHT * scale
    atlas_width = FONT_WIDTH_PIXELS * scale
    atlas_height = FONT_HEIGHT_PIXELS * scale
    rendered = Image.new("RGB", (960, 720), "#171513")
    draw = ImageDraw.Draw(rendered)
    draw.text((24, 18), "HM BTN 8x12 FONT PREVIEW", fill="#f7efe0")
    draw.text((24, 40), "Complete 0x00-0x9F atlas", fill="#b9aa97")
    atlas_left = 24
    atlas_top = 62
    for token in range(GLYPH_COUNT):
        x = (token % GLYPH_COLUMNS) * GLYPH_WIDTH
        y = (token // GLYPH_COLUMNS) * GLYPH_HEIGHT
        glyph = atlas.crop((x, y, x + GLYPH_WIDTH, y + GLYPH_HEIGHT))
        mask = glyph.point(lambda value: 255 if value else 0).resize(
            (cell_width, cell_height),
            Image.Resampling.NEAREST,
        )
        left = atlas_left + (token % GLYPH_COLUMNS) * cell_width
        top = atlas_top + (token // GLYPH_COLUMNS) * cell_height
        rendered.paste(Image.new("RGB", mask.size, "#f7efe0"), (left, top), mask)
    for token in range(GLYPH_COUNT):
        left = atlas_left + (token % GLYPH_COLUMNS) * cell_width
        top = atlas_top + (token // GLYPH_COLUMNS) * cell_height
        draw.rectangle(
            (left, top, left + cell_width - 1, top + cell_height - 1),
            outline="#665c50",
        )

    panel_left = atlas_left + atlas_width + 28
    draw.text((panel_left, 40), "Mapped glyphs", fill="#b9aa97")
    ordered_map = sorted(glyph_map.items(), key=lambda item: item[1])
    if ordered_map:
        selected_character, selected_token = ordered_map[0]
        draw.text(
            (panel_left, 68),
            f"Single: U+{ord(selected_character):04X}  token {selected_token:02X}",
            fill="#f7efe0",
        )
        _paste_preview_glyph(
            rendered,
            atlas,
            selected_token,
            panel_left,
            94,
            scale=12,
            foreground="#f7efe0",
        )
    else:
        draw.text(
            (panel_left, 68),
            "No custom glyphs: CSV currently uses English fallback only.",
            fill="#f7efe0",
        )

    map_top = 258
    for index, (_character, token) in enumerate(ordered_map[:48]):
        column = index % 6
        row = index // 6
        left = panel_left + column * 61
        top = map_top + row * 42
        draw.rectangle((left, top, left + 35, top + 35), outline="#665c50")
        _paste_preview_glyph(
            rendered,
            atlas,
            token,
            left + 6,
            top,
            scale=3,
            foreground="#f7efe0",
        )
        draw.text((left + 38, top + 11), f"{token:02X}", fill="#b9aa97")

    dialogue_box = (24, atlas_top + atlas_height + 22, 936, 696)
    draw.rounded_rectangle(
        dialogue_box,
        radius=12,
        fill="#d7c5a3",
        outline="#fff4da",
        width=4,
    )
    draw.rounded_rectangle(
        (
            dialogue_box[0] + 8,
            dialogue_box[1] + 8,
            dialogue_box[2] - 8,
            dialogue_box[3] - 8,
        ),
        radius=8,
        fill="#564837",
        outline="#2c241c",
        width=3,
    )
    draw.text(
        (dialogue_box[0] + 24, dialogue_box[1] + 18),
        "In-game style dialogue sample",
        fill="#eadcc1",
    )
    _draw_dialogue_sample(
        rendered,
        atlas,
        glyph_map,
        dialogue_box[0] + 28,
        dialogue_box[1] + 50,
        scale=4,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.stem}-",
        suffix=output_path.suffix or ".png",
        dir=output_path.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)
    try:
        rendered.save(temporary, format="PNG")
        os.replace(temporary, output_path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _paste_preview_glyph(
    destination: Image.Image,
    atlas: Image.Image,
    token: int,
    left: int,
    top: int,
    *,
    scale: int,
    foreground: str,
) -> None:
    x = (token % GLYPH_COLUMNS) * GLYPH_WIDTH
    y = (token // GLYPH_COLUMNS) * GLYPH_HEIGHT
    glyph = atlas.crop((x, y, x + GLYPH_WIDTH, y + GLYPH_HEIGHT))
    mask = glyph.point(lambda value: 255 if value else 0).resize(
        (GLYPH_WIDTH * scale, GLYPH_HEIGHT * scale),
        Image.Resampling.NEAREST,
    )
    destination.paste(Image.new("RGB", mask.size, foreground), (left, top), mask)


def _draw_dialogue_sample(
    destination: Image.Image,
    atlas: Image.Image,
    glyph_map: Mapping[str, int],
    left: int,
    top: int,
    *,
    scale: int,
) -> None:
    if not glyph_map:
        ImageDraw.Draw(destination).text(
            (left, top),
            "Add Thai text to translation_th to preview its glyphs.",
            fill="#f4ead7",
        )
        return
    candidates = ("สวัสดีชาวฟาร์ม", "ทดสอบภาษาไทย", "ปลูกผักเลี้ยงสัตว์")
    sample = next(
        (
            candidate
            for candidate in candidates
            if all(
                character == " " or character in glyph_map for character in candidate
            )
        ),
        "",
    )
    if not sample:
        bases = [
            character
            for character, _token in sorted(glyph_map.items(), key=lambda item: item[1])
            if not unicodedata.category(character).startswith("M")
        ]
        marks = [
            character
            for character, _token in sorted(glyph_map.items(), key=lambda item: item[1])
            if unicodedata.category(character).startswith("M")
        ]
        sample = "".join(bases[:20])
        if bases and marks:
            sample += " " + "".join(bases[0] + mark for mark in marks[:6])

    cursor_x = left
    cursor_y = top
    index = 0
    while index < len(sample):
        character = sample[index]
        if character == " ":
            cursor_x += GLYPH_WIDTH * scale
            index += 1
            continue
        cluster = [character]
        index += 1
        while index < len(sample) and unicodedata.category(sample[index]).startswith(
            "M"
        ):
            cluster.append(sample[index])
            index += 1
        marks = [item for item in cluster if unicodedata.category(item).startswith("M")]
        bases = [
            item for item in cluster if not unicodedata.category(item).startswith("M")
        ]
        if cursor_x + GLYPH_WIDTH * scale > 900:
            cursor_x = left
            cursor_y += GLYPH_HEIGHT * scale
        for item in marks + bases:
            token = glyph_map.get(item)
            if token is not None:
                _paste_preview_glyph(
                    destination,
                    atlas,
                    token,
                    cursor_x,
                    cursor_y,
                    scale=scale,
                    foreground="#211b15",
                )
        if bases:
            cursor_x += GLYPH_WIDTH * scale


def atlas_image(raw: bytes) -> Image.Image:
    if len(raw) != FONT_WIDTH_WORDS * 2 * FONT_HEIGHT_PIXELS:
        raise FontBuildError("font atlas raw data has an unexpected size")
    image = Image.new("L", (FONT_WIDTH_PIXELS, FONT_HEIGHT_PIXELS))
    pixels = image.load()
    stride = FONT_WIDTH_WORDS * 2
    for y in range(FONT_HEIGHT_PIXELS):
        for byte_x in range(stride):
            value = raw[y * stride + byte_x]
            pixels[byte_x * 2, y] = value & 0x0F
            pixels[byte_x * 2 + 1, y] = (value >> 4) & 0x0F
    return image


def _render_bdf_glyphs(
    characters: Sequence[str],
    profile: FontProfile,
    source: Mapping[str, BdfGlyph],
) -> tuple[dict[str, GlyphBitmap], list[FontWarning]]:
    result: dict[str, GlyphBitmap] = {}
    warnings: list[FontWarning] = []
    nominal_advance = _nominal_bdf_advance(source)
    for character in characters:
        glyph = source.get(character)
        if glyph is None:
            warnings.append(
                FontWarning(
                    "missing-glyph",
                    character,
                    f"BDF font has no U+{ord(character):04X}",
                    fatal=True,
                )
            )
            result[character] = _empty_bitmap(character)
            continue
        dx, dy = _glyph_offset(profile, character)
        canvas = [[False] * GLYPH_WIDTH for _ in range(GLYPH_HEIGHT)]
        clipped = False
        native_top = profile.baseline - (glyph.height + glyph.y_offset)
        native_left = glyph.x_offset
        if unicodedata.category(character).startswith("M"):
            # Thai BDF marks have zero advance and a negative bearing because
            # normal text engines draw them after advancing past the base.
            # This game emits marks before the base, so convert that bearing
            # back into a position within the base cell. Bits'N'Picas trims
            # transparent columns on export (for example BBX 1 -1 instead of
            # BBX 6 -6); using advance + bearing keeps both forms identical.
            if glyph.advance_x == 0 and native_left < 0:
                native_left = nominal_advance + native_left
            native_top = max(0, min(native_top, GLYPH_HEIGHT - glyph.height))
        top = native_top + profile.y_offset + dy
        left = native_left + profile.x_offset + dx
        for row_index, row_bits in enumerate(glyph.bitmap_rows):
            for x in range(glyph.width):
                bit = 1 << (glyph.bitmap_bits - 1 - x)
                if not (row_bits & bit):
                    continue
                target_x = left + x
                target_y = top + row_index
                if 0 <= target_x < GLYPH_WIDTH and 0 <= target_y < GLYPH_HEIGHT:
                    canvas[target_y][target_x] = True
                else:
                    clipped = True
        bitmap = GlyphBitmap(
            character,
            tuple(tuple(row) for row in canvas),
        )
        result[character] = bitmap
        warnings.extend(_bitmap_warnings(bitmap, clipped))
    return result, warnings


def _nominal_bdf_advance(source: Mapping[str, BdfGlyph]) -> int:
    space = source.get(" ")
    if space is not None and 0 < space.advance_x <= GLYPH_WIDTH:
        return space.advance_x
    counts = Counter(
        glyph.advance_x
        for character, glyph in source.items()
        if not unicodedata.category(character).startswith("M")
        and 0 < glyph.advance_x <= GLYPH_WIDTH
    )
    if counts:
        return counts.most_common(1)[0][0]
    return GLYPH_WIDTH


def _render_truetype_glyphs(
    characters: Sequence[str],
    profile: FontProfile,
    source: Path,
) -> tuple[dict[str, GlyphBitmap], list[FontWarning]]:
    try:
        font = ImageFont.truetype(str(source), profile.font_size)
    except OSError as exc:
        raise FontBuildError(f"cannot load TTF/OTF font: {source}") from exc
    result: dict[str, GlyphBitmap] = {}
    warnings: list[FontWarning] = []
    margin = 16
    for character in characters:
        dx, dy = _glyph_offset(profile, character)
        canvas = Image.new("L", (GLYPH_WIDTH + margin * 2, GLYPH_HEIGHT + margin * 2))
        draw = ImageDraw.Draw(canvas)
        origin = (
            margin + profile.x_offset + dx,
            margin + profile.baseline + profile.y_offset + dy,
        )
        try:
            draw.text(
                origin,
                character,
                font=font,
                fill=255,
                anchor="ls",
                stroke_width=profile.stroke_width,
            )
        except ValueError:
            draw.text(
                origin,
                character,
                font=font,
                fill=255,
                stroke_width=profile.stroke_width,
            )
        thresholded = canvas.point(
            lambda value: 255 if value >= profile.threshold else 0
        )
        bbox = thresholded.getbbox()
        target_box = (
            margin,
            margin,
            margin + GLYPH_WIDTH,
            margin + GLYPH_HEIGHT,
        )
        clipped = bool(
            bbox
            and (
                bbox[0] < target_box[0]
                or bbox[1] < target_box[1]
                or bbox[2] > target_box[2]
                or bbox[3] > target_box[3]
            )
        )
        cropped = thresholded.crop(target_box)
        pixels = cropped.load()
        bitmap = GlyphBitmap(
            character,
            tuple(
                tuple(bool(pixels[x, y]) for x in range(GLYPH_WIDTH))
                for y in range(GLYPH_HEIGHT)
            ),
        )
        result[character] = bitmap
        warnings.extend(_bitmap_warnings(bitmap, clipped))
        occupied = sum(value for row in bitmap.pixels for value in row)
        if 0 < occupied <= 2:
            warnings.append(
                FontWarning(
                    "low-detail",
                    character,
                    f"U+{ord(character):04X} has only {occupied} lit pixels",
                )
            )
    return result, warnings


def _bitmap_warnings(bitmap: GlyphBitmap, clipped: bool) -> list[FontWarning]:
    warnings: list[FontWarning] = []
    if not any(value for row in bitmap.pixels for value in row):
        warnings.append(
            FontWarning(
                "empty-glyph",
                bitmap.character,
                f"U+{ord(bitmap.character):04X} renders as an empty glyph",
                fatal=True,
            )
        )
    if clipped:
        warnings.append(
            FontWarning(
                "clipped-glyph",
                bitmap.character,
                f"U+{ord(bitmap.character):04X} extends outside 8x12",
            )
        )
    return warnings


def _glyph_offset(profile: FontProfile, character: str) -> tuple[int, int]:
    value = profile.per_glyph_offsets.get(character, [0, 0])
    if len(value) != 2:
        raise FontBuildError(
            f"per_glyph_offsets for U+{ord(character):04X} must be [x, y]"
        )
    return int(value[0]), int(value[1])


def _empty_bitmap(character: str) -> GlyphBitmap:
    return GlyphBitmap(
        character,
        tuple(tuple(False for _ in range(GLYPH_WIDTH)) for _ in range(GLYPH_HEIGHT)),
    )


def _clear_glyph(atlas: bytearray, token: int) -> None:
    x0 = (token % GLYPH_COLUMNS) * GLYPH_WIDTH
    y0 = (token // GLYPH_COLUMNS) * GLYPH_HEIGHT
    for y in range(y0, y0 + GLYPH_HEIGHT):
        for x in range(x0, x0 + GLYPH_WIDTH):
            _set_atlas_pixel(atlas, x, y, 0)


def _write_glyph(
    atlas: bytearray,
    token: int,
    bitmap: GlyphBitmap,
    palette_index: int,
) -> None:
    if not 1 <= palette_index <= 15:
        raise FontBuildError("font palette index must be in the range 1..15")
    x0 = (token % GLYPH_COLUMNS) * GLYPH_WIDTH
    y0 = (token // GLYPH_COLUMNS) * GLYPH_HEIGHT
    for y, row in enumerate(bitmap.pixels):
        for x, value in enumerate(row):
            if value:
                _set_atlas_pixel(atlas, x0 + x, y0 + y, palette_index)


def _set_atlas_pixel(atlas: bytearray, x: int, y: int, value: int) -> None:
    stride = FONT_WIDTH_WORDS * 2
    index = y * stride + x // 2
    if x & 1:
        atlas[index] = (atlas[index] & 0x0F) | ((value & 0x0F) << 4)
    else:
        atlas[index] = (atlas[index] & 0xF0) | (value & 0x0F)


def _bdf_encoding_to_char(encoding: int) -> str | None:
    if encoding < 0:
        return None
    if encoding <= 0x10FFFF:
        if 0xA1 <= encoding <= 0xFB:
            try:
                return bytes([encoding]).decode("tis-620")
            except UnicodeDecodeError:
                pass
        try:
            return chr(encoding)
        except ValueError:
            return None
    return None
