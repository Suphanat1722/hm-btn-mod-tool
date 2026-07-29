from __future__ import annotations

from hm_btn_tool.vcdiff import apply_vcdiff_patch, create_vcdiff_patch


def test_vcdiff_changed_ranges_round_trip(tmp_path) -> None:
    source = tmp_path / "source.bin"
    target = tmp_path / "target.bin"
    patch = tmp_path / "change.xdelta"
    output = tmp_path / "output.bin"
    before = bytes(range(256)) * 4
    after = bytearray(before)
    after[17:29] = b"hello world!"
    after[700:710] = b"0123456789"
    source.write_bytes(before)
    target.write_bytes(after)

    create_vcdiff_patch(
        source,
        target,
        patch,
        [(17, 29), (700, 710)],
        window_size=128,
    )
    apply_vcdiff_patch(source, patch, output)
    assert output.read_bytes() == bytes(after)
    assert patch.read_bytes().startswith(b"\xd6\xc3\xc4\x00\x00")
