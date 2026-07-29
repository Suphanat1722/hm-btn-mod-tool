from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault(
    "PYTHAINLP_DATA",
    str(Path(tempfile.gettempdir()) / "hm-btn-pythainlp-tests"),
)

ROM_PATH = (
    Path(__file__).resolve().parents[2]
    / "ROM"
    / "Harvest Moon - Back to Nature (USA).bin"
)


@pytest.fixture(scope="session")
def rom_path() -> Path:
    if not ROM_PATH.is_file():
        pytest.skip("the supported USA BIN is not present")
    return ROM_PATH
