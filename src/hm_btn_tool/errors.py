from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class HmBtnError(Exception):
    """Base class for expected, user-facing failures."""

    code = "tool_error"

    def __init__(
        self,
        message: str,
        *,
        context: Mapping[str, Any] | None = None,
        hint: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.context = dict(context or {})
        self.hint = hint

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "context": self.context,
            "hint": self.hint,
        }


class RomValidationError(HmBtnError):
    """The selected disc image does not match a supported game profile."""

    code = "rom_validation_error"


class FormatError(HmBtnError):
    """A game or project file is malformed."""

    code = "format_error"


class TranslationValidationError(HmBtnError):
    """One or more translation rows cannot be encoded safely."""

    code = "translation_validation_error"


class FontBuildError(HmBtnError):
    """The selected font cannot be converted safely."""

    code = "font_build_error"


class GraphicsError(HmBtnError):
    """A graphics catalog, image, or override cannot be processed safely."""

    code = "graphics_error"


class BuildError(HmBtnError):
    """The output disc could not be built or verified."""

    code = "build_error"


class OperationCancelled(HmBtnError):
    """A long-running operation was cancelled safely by the user."""

    code = "operation_cancelled"
