"""Application entrypoint for Laravel Log Analyzer."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from . import __version__
from .ui.main_window import MainWindow
from .ui.session_temp import cleanup_legacy_dir


def resource_path(relative: str) -> Path:
    """Path to a bundled resource, both from source and inside the PyInstaller exe."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / relative
    # src/laravel_log_analyzer/main.py -> project root
    return Path(__file__).resolve().parents[2] / relative


def _install_qt_translation(app: QApplication) -> None:
    """Translate Qt's own strings (Yes/No/Cancel, file dialogs) to Russian."""
    translator = QTranslator(app)
    path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if translator.load(QLocale(QLocale.Language.Russian), "qtbase", "_", path):
        app.installTranslator(translator)


_SAMPLE = (
    '[2026-04-12 10:15:01] production.ERROR: Boom {"exception":"[object] '
    "(RuntimeException(code: 0): Boom at /var/www/app/A.php:12)\n[stacktrace]\n"
    '#0 /var/www/app/A.php(12): a()\n#1 {main}"}\n'
)


def self_test(report_path: str | None) -> int:
    """Smoke-test a built exe: start Qt headless, build the UI, exercise core code.

    Used by build.bat right after PyInstaller to make sure that trimming DLLs
    did not break anything. Writes "OK" or a traceback to `report_path`.
    """
    import os
    import traceback

    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    lines: list[str] = []
    code = 0
    try:
        import paramiko  # noqa: F401 - must be importable in the bundle

        from . import secret_store
        from .ai_analyzer import redact_sensitive_text
        from .parser import LaravelLogParser

        app = QApplication([sys.argv[0]])
        _install_qt_translation(app)
        entry = LaravelLogParser().parse_text(_SAMPLE)[0]
        assert entry.exception_class == "RuntimeException", entry.exception_class
        assert len(entry.stack_trace) == 2
        assert "<REDACTED" in redact_sensitive_text("mysql://u:p@h/db")
        window = MainWindow()
        window.show()
        app.processEvents()
        window.close()
        lines.append(f"Qt platform: {app.platformName()}")
        lines.append(f"keyring available: {secret_store.is_available()}")
        icon_ok = resource_path("assets/app.ico").is_file()
        lines.append(f"icon bundled: {icon_ok}")
        lines.append("OK")
    except Exception:  # noqa: BLE001 - report everything
        lines.append(traceback.format_exc())
        lines.append("FAILED")
        code = 1
    text = "\n".join(lines) + "\n"
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    else:
        print(text)
    return code


def main(argv: list[str] | None = None) -> int:
    args = sys.argv if argv is None else argv
    if "--self-test" in args:
        idx = args.index("--self-test")
        return self_test(args[idx + 1] if idx + 1 < len(args) else None)

    app = QApplication(args)
    app.setApplicationName("Laravel Log Analyzer")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("LaravelLogAnalyzer")
    _install_qt_translation(app)

    icon_file = resource_path("assets/app.ico")
    if icon_file.is_file():
        app.setWindowIcon(QIcon(str(icon_file)))

    cleanup_legacy_dir()

    initial_paths = [Path(p) for p in args[1:] if Path(p).exists()]
    window = MainWindow(initial_paths=initial_paths or None)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
