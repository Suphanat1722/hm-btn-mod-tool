# HM BTN Mod Tool

HM BTN Mod Tool is a Windows modding platform for **Harvest Moon: Back to
Nature (USA)**. It provides a project-based GUI and CLI for text translation,
bitmap fonts, verified graphics formats, executable patches, and reproducible
BIN/CUE/VCDIFF builds.

## Features

- Project-based Windows GUI and grouped command-line interface.
- Thai translation editor with word-aware search, match highlighting,
  validation, undo/redo, atomic saves, backups, and crash recovery.
- Thai bitmap-font preview and build integration.
- Graphics discovery, preview, export, and capability-checked import.
- Reproducible BIN/CUE builds and compact VCDIFF patches.
- Source-ROM verification before extraction or build.

The tool never modifies the source ROM. It accepts only the supported USA BIN
with SHA-256:

`41F81532A5FD70D6F79E7B5750513C35EEE732D5E31BA144A1DB7E90D84D97DE`

No ROM, extracted game data, translation project, or patch is included in this
repository. You must provide your own legally obtained disc image.

## Install the Windows app

Download `HM_BTN_Mod_Tool_Windows_x64.zip` from the
[latest GitHub Release](../../releases/latest), extract the entire ZIP, and run
`HM_BTN_Mod_Tool_GUI.exe`. Python is not required for the portable release.

Requirements:

- 64-bit Windows 10 or Windows 11;
- a legally obtained USA BIN/CUE disc image matching the hash above;
- enough free space for the source image and generated build.

## Install for development

Install Python 3.11 or newer, clone this repository, and run:

```powershell
python -m pip install -e ".[dev]"
```

Start the GUI:

```powershell
hm-btn-gui
```

Inspect the grouped CLI:

```powershell
hm-btn --help
hm-btn rom inspect "path\to\game.bin"
```

Create a portable project workspace:

```powershell
hm-btn project init "path\to\game.bin" "path\to\workspace"
hm-btn text extract "path\to\workspace\hm-btn-project.json"
hm-btn graphics scan "path\to\workspace\hm-btn-project.json"
hm-btn project validate "path\to\workspace\hm-btn-project.json"
hm-btn project build "path\to\workspace\hm-btn-project.json"
```

The Text page contains an editor for `translation_th`, `status`, and `note`.
Saving is explicit and atomic. Backups and crash-recovery drafts are stored
under the workspace-local `.hm-btn` directory.

## Build a portable release

Install the release dependencies and run the packaging and verification
scripts:

```powershell
python -m pip install -e ".[dev,release]"
powershell -ExecutionPolicy Bypass -File scripts/build_portable.ps1
powershell -ExecutionPolicy Bypass -File scripts/verify_release.ps1 `
  -Archive dist/HM_BTN_Mod_Tool_Windows_x64.zip
```

Pushing a version tag such as `v1.0.0` runs the Windows release workflow and
publishes the verified ZIP plus its SHA-256 checksum.

## Architecture and contribution

- [Architecture](docs/ARCHITECTURE.md)
- [Project format](docs/PROJECT_FORMAT.md)
- [CLI migration from 0.5.x](docs/CLI_MIGRATION.md)
- [Publishing to GitHub](docs/PUBLISHING.md)
- [Contributing](CONTRIBUTING.md)
- [Security policy](SECURITY.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)

Run the public test suite without a ROM:

```powershell
python -m pytest -m "not rom"
```

Run opt-in real-ROM integration tests by placing the supported BIN in the
workspace-level `ROM` directory:

```powershell
python -m pytest -m rom
```

## Legal

HM BTN Mod Tool is an independent community project. It is not affiliated
with, endorsed by, or sponsored by the game's developers, publishers, or
rights holders. The software is licensed under the [MIT License](LICENSE).
Bundled dependency and font notices are preserved in
[Third-party notices](THIRD_PARTY_NOTICES.md).
