from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLocale, QSettings
from PySide6.QtWidgets import QApplication

from .profile import APP_NAME, VERSION
from .ui import MainWindow
from .ui.i18n import UiLanguage


def main() -> int:
    if "--version" in sys.argv:
        print(f"{APP_NAME} {VERSION}")
        return 0
    # UI translation and numeric formatting are intentionally independent.
    # Technical values always use ASCII 0-9, even on Windows configured to
    # display native Thai digits.
    QLocale.setDefault(QLocale.c())
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(VERSION)
    settings = QSettings("HM-BTN", "HM-BTN-Mod-Tool")
    language = UiLanguage.parse(settings.value("ui/language", "en"))
    window = MainWindow(language)
    if "--smoke-test" in sys.argv:
        valid = (
            window.pages.count() == 6
            and Path(window.font_edit.text()).is_file()
            and window.minimumWidth() <= 1024
        )
        return 0 if valid else 3
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
