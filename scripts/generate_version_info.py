from __future__ import annotations

import argparse
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from hm_btn_tool._version import __version__  # noqa: E402


def render_version_info() -> str:
    parts = [int(value) for value in __version__.split(".")]
    if len(parts) != 3:
        raise ValueError("version must use MAJOR.MINOR.PATCH")
    file_version = (*parts, 0)
    dotted = ".".join(str(value) for value in file_version)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={file_version!r},
    prodvers={file_version!r},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'HM BTN Mod Tool'),
          StringStruct('FileDescription', 'HM BTN Mod Tool'),
          StringStruct('FileVersion', '{dotted}'),
          StringStruct('InternalName', 'HM_BTN_Mod_Tool_GUI'),
          StringStruct('OriginalFilename', 'HM_BTN_Mod_Tool_GUI.exe'),
          StringStruct('ProductName', 'HM BTN Mod Tool'),
          StringStruct('ProductVersion', '{__version__}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render_version_info(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
