from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .profile import (
    APP_NAME,
    ARCHIVE_NAMES,
    EXECUTABLE_NAME,
    MESSAGE_ARCHIVE_INDICES,
    MESSAGE_RECORD_COUNTS,
    ROM_SHA256,
    ROM_SIZE,
)


@dataclass(frozen=True)
class RomIdentity:
    sha256: str
    size: int


class GameProfile(Protocol):
    """Internal contract for a supported game/revision."""

    @property
    def profile_id(self) -> str: ...

    @property
    def display_name(self) -> str: ...

    @property
    def rom(self) -> RomIdentity: ...

    @property
    def executable_name(self) -> str: ...

    @property
    def archive_names(self) -> tuple[str, ...]: ...

    @property
    def message_archive_indices(self) -> tuple[int, ...]: ...

    @property
    def message_record_counts(self) -> tuple[int, ...]: ...


@dataclass(frozen=True)
class HarvestMoonBtnUsaProfile:
    profile_id: str = "hm-btn-usa"
    display_name: str = "Harvest Moon: Back to Nature (USA)"
    rom: RomIdentity = RomIdentity(ROM_SHA256, ROM_SIZE)
    executable_name: str = EXECUTABLE_NAME
    archive_names: tuple[str, ...] = ARCHIVE_NAMES
    message_archive_indices: tuple[int, ...] = MESSAGE_ARCHIVE_INDICES
    message_record_counts: tuple[int, ...] = MESSAGE_RECORD_COUNTS


_PROFILES: dict[str, GameProfile] = {
    "hm-btn-usa": HarvestMoonBtnUsaProfile(),
}


def get_game_profile(profile_id: str) -> GameProfile:
    try:
        return _PROFILES[profile_id]
    except KeyError as exc:
        raise KeyError(f"unknown game profile: {profile_id}") from exc


def game_profiles() -> tuple[GameProfile, ...]:
    return tuple(_PROFILES.values())


PRODUCT_NAME = APP_NAME
