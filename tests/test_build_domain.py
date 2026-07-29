from __future__ import annotations

import pytest

from hm_btn_tool.domain import LogicalPatch, PatchSet
from hm_btn_tool.errors import BuildError


def test_patch_set_keeps_order_and_accepts_identical_overlap() -> None:
    patches = PatchSet()
    first = LogicalPatch("text", 100, 20, b"abcd", "message")
    second = LogicalPatch("font", 100, 22, b"cdxy", "font")
    patches.add(first)
    patches.add(second)
    assert patches.operations == (first, second)


def test_patch_set_rejects_conflicting_overlap() -> None:
    patches = PatchSet()
    patches.add(LogicalPatch("text", 100, 20, b"abcd", "message"))
    with pytest.raises(BuildError, match="message and font"):
        patches.add(LogicalPatch("font", 100, 22, b"ZZ", "font"))


def test_patch_set_treats_different_extents_as_independent() -> None:
    patches = PatchSet()
    patches.add(LogicalPatch("text", 100, 20, b"abcd"))
    patches.add(LogicalPatch("executable", 200, 20, b"ZZZZ"))
    assert len(patches.operations) == 2
