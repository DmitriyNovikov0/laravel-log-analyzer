# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Laravel Log Analyzer.

Build with build.bat (or: pyinstaller --noconfirm --clean LaravelLogAnalyzer.spec).

The app only uses QtCore, QtGui and QtWidgets, but PySide6's hooks pull in a lot
more (Qt Quick/QML, PDF, networking, a 20 MB software OpenGL renderer, 7 MB of
translations, dozens of plugins). Everything below trims that down: the
uncompressed payload goes from ~110 MB to ~45 MB.
"""

import re
from pathlib import Path

ROOT = Path(SPECPATH)
APP_NAME = "LaravelLogAnalyzer"

# --- Python modules we never import (stops hooks from collecting their DLLs) ---
EXCLUDED_MODULES = [
    # Unused Qt bindings
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtQuickWidgets",
    "PySide6.QtQuickControls2", "PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets",
    "PySide6.QtPdf", "PySide6.QtPdfWidgets", "PySide6.QtSvg", "PySide6.QtSvgWidgets",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtWebSockets", "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtGraphs", "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtSql",
    "PySide6.QtTest", "PySide6.QtXml", "PySide6.QtBluetooth",
    "PySide6.QtPositioning", "PySide6.QtLocation", "PySide6.QtSensors",
    "PySide6.QtSerialPort", "PySide6.QtTextToSpeech", "PySide6.QtHelp",
    "PySide6.QtDesigner", "PySide6.QtUiTools", "PySide6.QtConcurrent",
    "PySide6.QtPrintSupport", "PySide6.QtSpatialAudio", "PySide6.QtStateMachine",
    "PySide6.QtRemoteObjects", "PySide6.QtScxml", "PySide6.QtNfc", "PySide6.QtHttpServer",
    # Dev tools / stdlib parts the app does not need
    "pygments", "pytest", "_pytest", "pluggy", "iniconfig", "PyInstaller",
    "tkinter", "_tkinter", "unittest", "pydoc", "pydoc_data", "lib2to3",
    "xmlrpc", "test", "pip",
    # NB: do not exclude "distutils"/"setuptools": on Python 3.12+ PyInstaller's
    # distutils hook aliases it to setuptools._distutils and fails if excluded.
]

# --- Binaries / data dropped after analysis (matched against the path inside the bundle) ---
EXCLUDED_BINARY_PATTERNS = [
    r"opengl32sw",                      # software OpenGL fallback, 20 MB; widgets use raster
    r"d3dcompiler",                     # only needed by Qt Quick / OpenGL
    r"Qt6(Quick|Qml|Pdf|OpenGL|Network|Svg|VirtualKeyboard|WebEngine|Multimedia|"
    r"Charts|DataVisualization|Graphs|3D|Sql|Test|Xml|Positioning|Sensors|"
    r"SerialPort|TextToSpeech|Help|Designer|UiTools|Concurrent|PrintSupport|"
    r"WebChannel|WebSockets|Labs|ShaderTools|SpatialAudio|StateMachine|Scxml)",
    r"Qt(Network|Qml|Quick|Pdf|OpenGL|Svg)\.(pyd|abi3\.so|so)",
]

# Qt plugins: keep only what a Windows widgets app needs.
KEEP_PLUGINS = {
    # qoffscreen is used by `LaravelLogAnalyzer.exe --self-test` (run by build.bat)
    "platforms": {"qwindows", "qoffscreen", "libqxcb", "libqoffscreen"},
    "styles": {"qmodernwindowsstyle", "qwindowsvistastyle"},
    "imageformats": {"qico"},
}

# Qt translations: keep only Russian (standard dialog buttons "Да/Нет" etc.).
KEEP_TRANSLATIONS = {"qtbase_ru.qm"}

_binary_re = re.compile("|".join(EXCLUDED_BINARY_PATTERNS), re.IGNORECASE)


def _keep(dest_name: str) -> bool:
    path = dest_name.replace("\\", "/")
    base = path.rsplit("/", 1)[-1]
    if _binary_re.search(base):
        return False
    m = re.search(r"/plugins/([^/]+)/", path)
    if m:
        kept = KEEP_PLUGINS.get(m.group(1))
        stem = base.split(".", 1)[0]
        return kept is not None and stem in kept
    if "/translations/" in path:
        return base in KEEP_TRANSLATIONS
    return True


def _filter(toc):
    kept, dropped = [], 0
    for entry in toc:
        if _keep(entry[0]):
            kept.append(entry)
        else:
            dropped += 1
    return kept, dropped


a = Analysis(
    [str(ROOT / "src" / "run.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=[(str(ROOT / "assets" / "app.ico"), "assets")],
    hiddenimports=["keyring.backends.Windows"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED_MODULES,
    noarchive=False,
    optimize=2,  # strip docstrings/asserts from bundled bytecode
)

a.binaries, _dropped_bin = _filter(a.binaries)
a.datas, _dropped_dat = _filter(a.datas)
print(f"[spec] dropped {_dropped_bin} binaries and {_dropped_dat} data files")

pyz = PYZ(a.pure)

_version_file = ROOT / "version_info.txt"
_icon_file = ROOT / "assets" / "app.ico"

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX would shave a few more MB but often triggers antivirus false
    # positives and slows down start-up, so it is off on purpose.
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version=str(_version_file) if _version_file.exists() else None,
    icon=str(_icon_file) if _icon_file.exists() else None,
)
