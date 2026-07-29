# Title graphics reverse-engineering report

Date: 2026-07-29

## Result

The Harvest Moon title logo has been located and decoded from the supported USA
ROM. It is not stored in `Obj/GF_TITLE.Bin`. That member is an executable overlay
which loads several ranges from archive member 0, `objcg/gf.bin`.

The proven logo asset is:

| Field | Value |
|---|---|
| Archive member | `objcg/gf.bin` (member 0) |
| Palette upload header | `+0x1C20C` |
| Palette data | `+0x1C218`, 256 RGB555 colours / 512 bytes |
| Image record header | `+0x1C418` |
| Compressed payload | `+0x1C424` |
| Compressed size | `0x6BD4` bytes |
| Record flags | `0x01` |
| VRAM rectangle | x=576, y=256, 128 words × 136 rows |
| Pixel format | indexed 8bpp |
| Exported dimensions | 256×136 pixels |
| Codec | the existing signed-RLE codec |
| Record end | `+0x22FF8` |

The palette upload is a second 12-byte upload record. Its flags are `0x06`, its
payload is raw, and its rectangle is x=320, y=510, 256 words × 1 row.

For the original raw Mode 2 BIN, `A_FILE.BIN` starts at LBA 182. The corresponding
physical raw-BIN offsets are:

| Item | Raw BIN offset |
|---|---|
| Palette header | `0x88CC4` |
| Palette data | `0x88CD0` |
| Image header | `0x88ED0` |
| Image payload | `0x88EDC` |
| First byte after record | `0x90A20` |

These physical offsets are evidence only. Production code must address the data
through the ISO entry, A_FILE member, and logical member offset so Mode 2 sector
headers and ECC/EDC remain handled by the existing disc layer.

## Verification

DuckStation's `DumpCPUToVRAMCopies` produced:

- upload 1980: the 256-colour palette;
- uploads 1981–2116: 136 consecutive rows, each 128 VRAM words wide.

Combining the two indexed pixels in every VRAM word reconstructs the
256×136 title logo. The preview is:

`build/research/runtime-runs/decoded_1980_1981-2116_8bpp.png`

Static verification then found the complete 256-colour palette at
`gf.bin+0x1C218`. Decoding the record at `gf.bin+0x1C418` with the project's
existing `signed_rle_decode` consumes exactly `0x6BD4` bytes and produces exactly
34,816 bytes (`256 × 136`).

The decoded ROM bytes and DuckStation upload bytes are identical. DuckStation's
debug PNG representation drops bit 15 of each 16-bit upload word; after masking
that display-only bit, every byte matches. The low byte of every word already
matches exactly, and every apparent high-byte difference is exactly XOR `0x80`.

SHA-256 evidence:

| Data | SHA-256 |
|---|---|
| 512-byte palette | `a24512aa4ea8608701dfd3a8c2d10f55e0c79dc691555e59e3b41e81b8e051df` |
| Complete image record | `25adc40a798295e29840c02462e272fa7d0b9d1fe16175a9cfc5d008f5500caf` |
| Compressed payload | `5a41e2041c0f2866c0bca5e47843f2749e00045d44a7e63380e3b782054e6048` |
| Decoded indices | `faf75b0f20df55f1110624e7736597d1d1a30e48932d108e036b2b0ec69c8e89` |
| Runtime preview PNG | `b4cf00c5241978bf72139ea979687fadcf64e9a1d83c14eeae752ee685ed4585` |

The same archive region is byte-identical in the tested Thai build and the
original supported USA ROM. No original ROM file was modified.

## Title menu labels and shared palettes

The title-screen labels are complete 4bpp signed-RLE images, not dialogue text
or glyph sequences. They are stored immediately after the title logo in
`objcg/gf.bin`:

| Image | CLUT header | Record | Dimensions | VRAM x/y | Packed bytes |
|---|---:|---:|---:|---:|---:|
| `PRESS START BUTTON` | `+0x22FF8` | `+0x23024` | 160x24 | 471/441 | `0x4AF` |
| `NEW GAME` | shared | `+0x234E0` | 80x24 | 555/324 | `0x25C` |
| `CONTINUE` | shared | `+0x23748` | 80x24 | 555/300 | `0x26F` |
| `Victor Interactive Software Inc.` | `+0x246B4` | `+0x246E0` | 256x24 | 576/481 | `0x4A0` |
| `© 2000 Natsume Inc.` | shared | `+0x24B8C` | 144x24 | 576/392 | `0x3F4` |

Every record has flags `0x00`, consumes its complete signed-RLE payload, and
decodes to `width_words * 2 * height` bytes. `NEW GAME` starts after one padding
byte following the `PRESS START BUTTON` record. `CONTINUE` begins immediately
after `NEW GAME`. The next CLUT header begins one byte after `CONTINUE`.

The current generic scanner only associates the first adjacent image record
with each raw CLUT. It therefore catalogues `PRESS START BUTTON` and the Victor
copyright line, but misses the later records which reuse those palettes. A
future scanner pass must continue walking valid adjacent RLE records, allowing
alignment padding, until a new CLUT or invalid record boundary is reached.

## Why scanner 0.3.0 missed it

The decoder itself is already suitable. Discovery is the problem.

`RleVram4bppCodec.probe()` first searches for the special palette-container
signature `0x100D`, then only parses RLE image records which immediately follow
that container. The title logo uses a different layout:

1. a generic 12-byte raw VRAM upload record (`flags=0x06`) containing the CLUT;
2. an adjacent generic 12-byte signed-RLE upload record (`flags=0x01`) containing
   the indexed image.

There is no `0x100D` container signature, so the valid RLE header at `0x1C418`
is never offered to `_parse_rle_record()`. The scanner therefore misses the
logo even though the existing decoder can decode it without changes.

`GF_TITLE.Bin` contributed misleading small sprite candidates because it
contains code, state tables, and some embedded graphics. Runtime and static
overlay analysis show that its title initialization loads `gf.bin` ranges
including `+0x2000..+0x24FFF`, which contains the proven logo records.

## Scanner design to implement next

This must be an extension of the current registry and manifest system, not a
separate program.

### 1. Separate record discovery from palette grouping

Add a record-first probe which walks every non-excluded archive member at
two-byte alignment and validates generic 12-byte upload headers independently:

- packed size must fit the member;
- x/y/width/height must fit PS1 VRAM;
- decoded byte count must equal `width_words × 2 × height`;
- signed-RLE must terminate exactly at the packed size;
- raw records must have payload size equal to the rectangle byte size;
- overlapping candidates must be resolved deterministically by confidence and
  exact consumption.

Known record flags must be classified explicitly. Unknown flags remain
read-only candidates; they must not be guessed as editable.

### 2. Build palette/image relationships after discovery

Create a second pass which associates:

- raw `16×1` or `256×1` RGB555 CLUT uploads;
- following 4bpp or 8bpp RLE image records;
- existing `0x100D` groups;
- TIM CLUT/image blocks.

Adjacency, colour count, decoded index range, member ownership, and runtime/VRAM
coordinates contribute evidence. The title pair at `0x1C20C`/`0x1C418` becomes
a fixed regression fixture.

### 3. Keep two output views

- Individual indexed PNG for translation/editing, preserving the exact palette.
- Composite/contact-sheet views using the record's VRAM rectangle and group
  metadata. Composites remain previews and are never imported.

### 4. Keep the new family export-only

Per project policy, generic-upload records must initially be
`candidate-readonly`. Preview and export are enabled. Import, override creation,
and build patching remain unavailable for this family until all of the following
are demonstrated:

- decode/encode/decode identity;
- packed output fits the proven allocation;
- a modified copy boots and renders correctly in an emulator;
- neighbouring records and archive offsets remain unchanged;
- the full existing test suite remains green.

The GUI must show this inside the existing Graphics tab. Do not ship a separate
executable. Import controls must be disabled or hidden for read-only assets.

### 5. Required regression tests

Add fixtures which assert:

- the title palette and image offsets above;
- 256 colours, 8bpp, 256×136 dimensions;
- exact compressed and decoded hashes above;
- exact RLE byte consumption;
- manifest inclusion with `candidate-readonly`;
- indexed PNG export and palette preservation;
- composite placement metadata;
- no import/override/build path for the new read-only family;
- unchanged output when no graphics overrides are selected;
- all existing text, font, disc, build, xdelta, and graphics tests still pass.

## Recommended implementation order

1. Add a generic upload-record parser and title regression fixture.
2. Add post-scan palette grouping and confidence/evidence fields.
3. Expose preview/export in the existing service, CLI, and GUI.
4. Scan all archive members and produce a coverage delta report.
5. Validate more runtime scenes and classify remaining flag/layout families.
6. Only after complete round-trip proof, design a separately reviewed import
   phase.
