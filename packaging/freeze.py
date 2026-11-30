from importlib.metadata import distribution
import os
from pathlib import Path
import sys

from PyInstaller.__main__ import run
from PySide6.QtCore import QLibraryInfo


root = Path(__file__).resolve().parents[1]
os.chdir(root)
os.environ.setdefault("PYINSTALLER_CONFIG_DIR", str(root / "build/pyinstaller-cache"))
tools = root / "build/ffmpeg/bin"
icon = root / "yaab/icon.png"
qt_translations = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
app_icon = {"win32": root / "packaging/yaab.ico", "darwin": root / "packaging/yaab.icns"}.get(sys.platform, icon)
suffix = ".exe" if sys.platform == "win32" else ""
arguments = [
    "--noconfirm", "--clean", "--onedir", "--windowed",
    "--name=YAAB", "--paths=.", "--specpath=build", "--icon", str(app_icon),
    "--copy-metadata", "yet-another-audiobook-builder",
    "--add-data", f"{icon}:yaab",
    "--add-data", f"{qt_translations / 'qtbase_uk.qm'}:yaab",
    "--add-data", f"{tools / 'COPYING.LGPLv2.1'}:ffmpeg",
]
# Preserve the Qt for Python notices from the installed wheels.
for package in ("PySide6-Essentials", "shiboken6"):
    wheel = distribution(package)
    for entry in wheel.files or []:
        if ".dist-info/licenses/" in str(entry):
            arguments.extend(["--add-data", f"{wheel.locate_file(entry)}:licenses/{package}"])
for name in ("ffmpeg", "ffprobe"):
    path = tools / (name + suffix)
    if not path.is_file():
        raise SystemExit(f"Missing {path}. Run packaging/build-ffmpeg.sh first.")
    arguments.extend(["--add-binary", f"{path}:ffmpeg"])
if sys.platform == "darwin":
    arguments.extend(["--target-architecture", "arm64", "--osx-bundle-identifier", "org.yaab.builder"])
run([*arguments, "yaab/__main__.py"])
