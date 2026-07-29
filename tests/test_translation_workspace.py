from __future__ import annotations

from dataclasses import replace

from hm_btn_tool.csvio import load_translation_csv, write_translation_csv
from hm_btn_tool.text import Message, token_hash
from hm_btn_tool.ui.translation_workspace import TranslationWorkspace


def _message() -> Message:
    tokens = (7, 0x24, 0x2B, 0x2B, 0x2E)
    return Message(
        "m0_0000",
        0,
        0,
        tokens,
        "Hello",
        token_hash(tokens),
        "",
    )


def test_translation_workspace_saves_and_clears_recovery(tmp_path) -> None:
    source = tmp_path / "translation.csv"
    write_translation_csv([_message()], source)
    workspace = TranslationWorkspace(source, tmp_path / ".hm-btn")
    row = replace(
        workspace.load_source()[0],
        translation_th="สวัสดี",
        status="draft",
    )
    workspace.write_recovery([row])
    assert workspace.recovery_path.is_file()
    assert workspace.load_recovery()[0].translation_th == "สวัสดี"
    backup = workspace.save([row])
    assert backup is not None and backup.is_file()
    assert not workspace.recovery_path.exists()
    assert load_translation_csv(source)[0].status == "draft"
