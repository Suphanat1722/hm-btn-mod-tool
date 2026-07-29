from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from .application import ModApplication, ProgressEvent
from .errors import HmBtnError
from .profile import VERSION

DEFAULT_OUTPUT_NAME = "Harvest Moon BTN USA [Mod].bin"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hm-btn",
        description="Harvest Moon: Back to Nature modding toolkit",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    groups = parser.add_subparsers(dest="group", required=True)

    rom = groups.add_parser("rom", help="inspect supported disc images")
    rom_commands = rom.add_subparsers(dest="action", required=True)
    inspect_command = rom_commands.add_parser("inspect")
    inspect_command.add_argument("rom", type=Path)
    inspect_command.add_argument("--json", action="store_true", dest="as_json")

    project = groups.add_parser("project", help="create, validate, and build projects")
    project_commands = project.add_subparsers(dest="action", required=True)
    init_command = project_commands.add_parser("init")
    init_command.add_argument("rom", type=Path)
    init_command.add_argument("workspace", type=Path)
    init_command.add_argument("--font", type=Path)
    validate_project_command = project_commands.add_parser("validate")
    validate_project_command.add_argument("project", type=Path)
    validate_project_command.add_argument("--output", type=Path)
    validate_project_command.add_argument("--json", action="store_true", dest="as_json")
    build_command = project_commands.add_parser("build")
    build_command.add_argument("project", type=Path)
    build_command.add_argument("--output", type=Path)
    build_command.add_argument("--overwrite", action="store_true")

    text = groups.add_parser(
        "text",
        help="extract and validate dialogue, system, and overlay text",
    )
    text_commands = text.add_subparsers(dest="action", required=True)
    extract_command = text_commands.add_parser("extract")
    extract_command.add_argument("project", type=Path)
    extract_command.add_argument("--refresh", action="store_true")
    validate_text_command = text_commands.add_parser("validate")
    validate_text_command.add_argument("project", type=Path)
    validate_text_command.add_argument("--json", action="store_true", dest="as_json")

    font = groups.add_parser("font", help="preview the configured game font")
    font_commands = font.add_subparsers(dest="action", required=True)
    preview_command = font_commands.add_parser("preview")
    preview_command.add_argument("project", type=Path)
    preview_command.add_argument("--output", type=Path)

    graphics = groups.add_parser("graphics", help="scan and edit graphics assets")
    graphics_commands = graphics.add_subparsers(dest="action", required=True)
    scan_command = graphics_commands.add_parser("scan")
    scan_command.add_argument("project", type=Path)
    scan_command.add_argument("--json", action="store_true", dest="as_json")

    export_command = graphics_commands.add_parser("export")
    export_command.add_argument("project", type=Path)
    export_command.add_argument("output", type=Path)
    export_command.add_argument("--asset", action="append", default=[], dest="assets")
    export_command.add_argument("--member", default="")
    export_command.add_argument("--all-readable", action="store_true")
    export_command.add_argument("--include-candidates", action="store_true")

    composite_command = graphics_commands.add_parser("composite")
    composite_command.add_argument("project", type=Path)
    composite_command.add_argument("output", type=Path)
    composite_command.add_argument("--member", required=True)
    composite_command.add_argument("--group-id", default="")
    composite_command.add_argument("--exclude-candidates", action="store_true")

    import_command = graphics_commands.add_parser("import")
    import_command.add_argument("project", type=Path)
    import_command.add_argument("asset_id")
    import_command.add_argument("png", type=Path)
    import_command.add_argument("--all-identical", action="store_true")

    remove_command = graphics_commands.add_parser("remove")
    remove_command.add_argument("project", type=Path)
    remove_command.add_argument("asset_id")

    validate_graphics_command = graphics_commands.add_parser("validate")
    validate_graphics_command.add_argument("project", type=Path)
    validate_graphics_command.add_argument(
        "--json", action="store_true", dest="as_json"
    )

    patch = groups.add_parser("patch", help="apply VCDIFF patches")
    patch_commands = patch.add_subparsers(dest="action", required=True)
    apply_command = patch_commands.add_parser("apply")
    apply_command.add_argument("source", type=Path)
    apply_command.add_argument("patch", type=Path)
    apply_command.add_argument("output", type=Path)
    return parser


def main(
    argv: Sequence[str] | None = None,
    application: ModApplication | None = None,
) -> int:
    _configure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    app = application or ModApplication()
    try:
        if args.group == "rom" and args.action == "inspect":
            value = app.inspect_rom(args.rom)
            if args.as_json:
                _print_json(value)
            else:
                print(f"ROM: {value['path']}")
                print(f"SHA-256: {value['sha256']}")
                print(
                    f"Volume: {value['volume_id']} | Sectors: {value['sector_count']:,}"
                )
                print(f"Dialogue messages: {value['message_total']:,}")
                print(f"System/overlay text: {value['system_text_total']:,}")
                print(f"Total translatable text: {value['text_total']:,}")
            return 0

        if args.group == "project" and args.action == "init":
            result = app.initialize_project(args.rom, args.workspace, args.font)
            print(f"Project: {result.project_path}")
            return 0

        if args.group == "project" and args.action == "validate":
            session = app.open_project(args.project)
            output = args.output or _default_build_output(session)
            result = app.validate_project(session, output)
            if args.as_json:
                _print_json(result)
            else:
                print("Validation passed." if result.ready else "Validation failed.")
                print(f"Translated text rows: {result.translated_count:,}")
                print(f"Custom glyphs: {result.glyph_count:,}")
                print(f"Graphics overrides: {result.graphics_override_count:,}")
                for issue in result.issues:
                    print(f"ERROR: {issue}")
            return 0 if result.ready else 1

        if args.group == "project" and args.action == "build":
            session = app.open_project(args.project)
            output = args.output or _default_build_output(session)
            result = app.build(
                session,
                output,
                overwrite=args.overwrite,
                progress=_console_progress,
            )
            print(f"BIN: {result.bin_path}")
            print(f"CUE: {result.cue_path}")
            if result.patch_path:
                print(f"Patch: {result.patch_path}")
            print(f"Report: {result.report_path}")
            print(f"SHA-256: {result.output_sha256}")
            return 0

        if args.group == "text" and args.action == "extract":
            session = app.open_project(args.project)
            result = app.extract_text(session, refresh=args.refresh)
            print(f"Wrote {result.row_count:,} rows: {result.path}")
            if result.backup_path:
                print(f"Backup: {result.backup_path}")
                print(f"Preserved rows: {result.preserved_count:,}")
            return 0

        if args.group == "text" and args.action == "validate":
            session = app.open_project(args.project)
            plan = app.validate_text(session)
            if args.as_json:
                _print_json(
                    {
                        "translated": plan.translated_count,
                        "glyph_map": plan.glyph_map,
                        "issues": [asdict(issue) for issue in plan.issues],
                    }
                )
            else:
                print(f"Translated rows: {plan.translated_count:,}")
                print(f"Custom glyphs: {len(plan.glyph_map):,}")
                for issue in plan.issues:
                    prefix = f"{issue.message_id}: " if issue.message_id else ""
                    print(f"{issue.severity.upper()}: {prefix}{issue.message}")
                if not plan.issues:
                    print("Validation passed.")
            return 1 if plan.errors else 0

        if args.group == "font" and args.action == "preview":
            session = app.open_project(args.project)
            output = args.output or (
                session.paths.output_directory / "font-preview.png"
            )
            result = app.preview_font(session, output)
            print(f"Preview: {output}")
            print(f"Compressed atlas: {result.packed_size:,} bytes")
            for warning in result.warnings:
                print(f"WARNING: {warning.message}")
            return 0

        if args.group == "graphics" and args.action == "scan":
            session = app.open_project(args.project)
            manifest = app.scan_graphics(session, progress=_console_progress)
            value = {
                "manifest": str(session.paths.graphics_manifest),
                "assets": len(manifest.assets),
                "editable": manifest.supported_count,
                "candidates": manifest.candidate_count,
                "groups": len(manifest.groups),
                "unsupported_groups": len(manifest.unsupported),
            }
            if args.as_json:
                _print_json(value)
            else:
                print(f"Manifest: {value['manifest']}")
                print(
                    f"Graphics: {value['editable']:,} editable / "
                    f"{value['assets']:,} catalogued"
                )
                print(f"Read-only candidates: {value['candidates']:,}")
            return 0

        if args.group == "graphics" and args.action == "export":
            session = app.open_project(args.project)
            paths = app.export_graphics(
                session,
                args.output,
                asset_ids=args.assets,
                archive_member=args.member,
                all_supported=args.all_readable,
                include_candidates=args.include_candidates,
            )
            print(f"Exported {len(paths):,} PNG files to: {args.output}")
            return 0

        if args.group == "graphics" and args.action == "composite":
            session = app.open_project(args.project)
            paths = app.export_composites(
                session,
                args.output,
                archive_member=args.member,
                group_id=args.group_id,
                include_candidates=not args.exclude_candidates,
            )
            print(f"Exported {len(paths):,} composite files to: {args.output}")
            return 0

        if args.group == "graphics" and args.action == "import":
            session = app.open_project(args.project)
            override = app.import_graphic(
                session,
                args.asset_id,
                args.png,
                apply_to_identical=args.all_identical,
            )
            print(f"Imported {override.asset_id}: {override.path}")
            return 0

        if args.group == "graphics" and args.action == "remove":
            session = app.open_project(args.project)
            removed = app.remove_graphic(session, args.asset_id)
            if not removed:
                print(f"No override registered for: {args.asset_id}")
                return 1
            print(f"Removed override: {args.asset_id}")
            return 0

        if args.group == "graphics" and args.action == "validate":
            session = app.open_project(args.project)
            prepared = app.validate_graphics(session)
            if args.as_json:
                _print_json(
                    {
                        "override_count": len(prepared),
                        "assets": [item.asset.asset_id for item in prepared],
                    }
                )
            else:
                print(f"Validated {len(prepared):,} graphics overrides.")
            return 0

        if args.group == "patch" and args.action == "apply":
            if args.output.exists():
                raise FileExistsError(args.output)
            app.apply_patch(args.source, args.patch, args.output)
            print(f"Output: {args.output}")
            return 0

        parser.error("unknown command")
    except (HmBtnError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


def _default_build_output(session) -> Path:
    return session.paths.output_directory / DEFAULT_OUTPUT_NAME


def _configure_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _console_progress(event: ProgressEvent) -> None:
    if event.current == 0 or event.current == event.total or event.current % 500 == 0:
        print(
            f"[{event.stage}] {event.current:,}/{event.total:,}",
            file=sys.stderr,
        )


def _print_json(value: Any) -> None:
    if is_dataclass(value):
        value = asdict(value)
    print(json.dumps(value, ensure_ascii=False, indent=2, default=str))
