import base64
from dataclasses import dataclass
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import ssl
import stat
import subprocess
import sys
from tempfile import mkdtemp
from threading import Event
import tomllib
from urllib.parse import quote
from urllib.request import Request, urlopen

import certifi

from yaab.i18n import tr
from yaab.project import Progress, check_cancel


REPOSITORY = "AlexVedun/YetAnotherAudiobookBuilder"
RELEASES = f"https://github.com/{REPOSITORY}/releases"
LATEST_RELEASE = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
ASSETS = {
    "linux": "YAAB-linux-x86_64.AppImage",
    "win32": "YAAB-windows-x64-setup.exe",
    "darwin": "YAAB-macos-arm64.dmg",
}


def app_version() -> str:
    source = Path(__file__).resolve().parents[1] / "pyproject.toml"
    if not getattr(sys, "frozen", False) and source.is_file():
        with source.open("rb") as file:
            return tomllib.load(file)["project"]["version"]
    return version("yet-another-audiobook-builder")


def stable_version(tag: str) -> tuple[int, ...]:
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise ValueError(tag)
    return tuple(int(part) for part in tag.removeprefix("v").split("."))


@dataclass(frozen=True)
class Asset:
    name: str
    url: str
    size: int
    digest: str


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    notes: str
    asset: Asset | None


def parse_release(data: bytes, current: str, platform: str) -> Release | None:
    payload = json.loads(data)
    tag = payload.get("tag_name", "")
    if payload.get("draft") or payload.get("prerelease") or stable_version(tag) <= stable_version(current):
        return None
    asset = None
    expected = ASSETS.get(platform)
    for candidate in payload.get("assets", []):
        if candidate.get("name") != expected or not expected:
            continue
        url = f"{RELEASES}/download/{quote(tag)}/{expected}"
        digest, size = candidate.get("digest"), candidate.get("size")
        if (
            candidate.get("browser_download_url") == url and
            isinstance(digest, str) and re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest) and
            type(size) is int and size > 0
        ):
            asset = Asset(expected, url, size, digest.split(":", 1)[1].lower())
        break
    return Release(tag.removeprefix("v"), f"{RELEASES}/tag/{quote(tag)}", payload.get("body") or "", asset)


def update_target() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    executable = Path(sys.executable).resolve()
    if sys.platform == "linux" and os.environ.get("APPIMAGE"):
        target = Path(os.environ["APPIMAGE"]).resolve()
        if target.is_file() and os.access(target.parent, os.W_OK):
            return target
    if sys.platform == "darwin":
        for target in executable.parents:
            if target.suffix == ".app" and not target.is_relative_to("/Volumes") and os.access(target.parent, os.W_OK):
                return target
    if sys.platform == "win32" and executable.name.lower() == "yaab.exe":
        # Only the Inno Setup installation can be replaced by the installer.
        if any(executable.parent.glob("unins*.exe")) and os.access(executable.parent, os.W_OK):
            return executable
    return None


def download_asset(asset: Asset, destination: Path, progress: Progress, cancel: Event) -> None:
    check_cancel(cancel)
    request = Request(asset.url, headers={"User-Agent": f"YAAB/{app_version()}"})
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=certifi.where())
    hashed = sha256()
    received = 0
    with urlopen(request, timeout=15, context=context) as response, destination.open("xb") as output:
        while True:
            check_cancel(cancel)
            chunk = response.read(128 * 1024)
            if not chunk:
                break
            received += len(chunk)
            if received > asset.size:
                raise ValueError(tr("The downloaded file does not match the release."))
            output.write(chunk)
            hashed.update(chunk)
            progress(received * 99 // asset.size, tr("Downloading Update…"))
    check_cancel(cancel)
    if received != asset.size or hashed.hexdigest() != asset.digest:
        raise ValueError(tr("The downloaded file does not match the release."))


def restart_environment() -> dict[str, str]:
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    for name in ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "QT_PLUGIN_PATH", "QML2_IMPORT_PATH"):
        env.pop(name, None)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original is not None:
        env["LD_LIBRARY_PATH"] = original
    elif sys.platform == "linux":
        env.pop("LD_LIBRARY_PATH", None)
    bundled = getattr(sys, "_MEIPASS", None)
    if sys.platform == "win32" and bundled and "PATH" in env:
        env["PATH"] = os.pathsep.join(
            entry for entry in env["PATH"].split(os.pathsep)
            if not Path(entry).is_relative_to(bundled)
        )
    return env


def install_appimage(downloaded: Path, target: Path) -> None:
    directory = Path(mkdtemp(prefix=".yaab-update-", dir=target.parent))
    staged = directory / target.name
    backup = directory / "previous"
    keep_backup = False
    try:
        shutil.copyfile(downloaded, staged)
        staged.chmod(stat.S_IMODE(target.stat().st_mode) | stat.S_IXUSR)
        shutil.copy2(target, backup)
        staged.replace(target)
        try:
            subprocess.Popen([str(target)], env=restart_environment(), start_new_session=True)
        except OSError:
            keep_backup = True
            backup.replace(target)
            keep_backup = False
            raise
    finally:
        if not keep_backup:
            shutil.rmtree(directory, ignore_errors=True)


WINDOWS_HELPER = r"""
$ErrorActionPreference = 'Stop'
try {
    Get-Process -Id ([int]$env:YAAB_PID) -ErrorAction SilentlyContinue | Wait-Process -Timeout 30
    $target = $env:YAAB_TARGET
    $directory = Split-Path -LiteralPath $target
    $arguments = @('/SILENT', '/SP-', '/NORESTART', '/NORESTARTAPPLICATIONS', ('/DIR="' + $directory + '"'))
    $setup = Start-Process -FilePath $env:YAAB_INSTALLER -ArgumentList $arguments -Wait -PassThru
    if ($setup.ExitCode -ne 0) { throw "Installer exit code: $($setup.ExitCode)" }
    Start-Process -FilePath $target
} catch {
    Add-Type -AssemblyName System.Windows.Forms
    [void][System.Windows.Forms.MessageBox]::Show($env:YAAB_UPDATE_ERROR, 'Yet Another Audiobook Builder')
} finally {
    Remove-Item -LiteralPath $env:YAAB_INSTALLER -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath (Split-Path -LiteralPath $env:YAAB_INSTALLER) -ErrorAction SilentlyContinue
}
"""


def launch_windows_installer(downloaded: Path, target: Path) -> None:
    import ctypes

    system = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    powershell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    encoded = base64.b64encode(WINDOWS_HELPER.encode("utf-16le")).decode("ascii")
    env = restart_environment()
    env.update(YAAB_PID=str(os.getpid()), YAAB_TARGET=str(target), YAAB_INSTALLER=str(downloaded),
               YAAB_UPDATE_ERROR=tr("Could not install the update. Open the release page to install it manually."))
    set_dll_directory = ctypes.windll.kernel32.SetDllDirectoryW
    set_dll_directory(None)
    try:
        subprocess.Popen(
            [str(powershell), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            env=env, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True,
        )
    finally:
        set_dll_directory(getattr(sys, "_MEIPASS", None))


MAC_HELPER = """
pid=$1
target=$2
stage=$3
staged="$stage/YAAB.app"
backup="$stage/previous.app"
for ((attempt=0; attempt<60; attempt++)); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.5
done
if kill -0 "$pid" 2>/dev/null; then
    rm -rf "$stage"
    exit 1
fi
if mv "$target" "$backup"; then
    if mv "$staged" "$target" && /usr/bin/open -n "$target"; then
        rm -rf "$stage"
        exit 0
    fi
    if [ -d "$target" ]; then mv "$target" "$stage/failed.app" || exit 1; fi
    mv "$backup" "$target" || exit 1
fi
rm -rf "$stage"
if [ -d "$target" ]; then /usr/bin/open -n "$target"; fi
exit 1
"""


def install_macos(downloaded: Path, target: Path) -> None:
    mount = downloaded.parent / "mount"
    mount.mkdir()
    stage = Path(mkdtemp(prefix=".yaab-update-", dir=target.parent))
    env = restart_environment()
    try:
        subprocess.run(
            ["/usr/bin/hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(downloaded)],
            check=True, env=env, capture_output=True,
        )
        try:
            app = mount / "YAAB.app"
            with (app / "Contents/Info.plist").open("rb") as file:
                if plistlib.load(file).get("CFBundleIdentifier") != "org.yaab.builder":
                    raise ValueError(tr("The disk image does not contain a valid YAAB application."))
            subprocess.run(["/usr/bin/ditto", str(app), str(stage / app.name)], check=True, env=env)
        finally:
            subprocess.run(
                ["/usr/bin/hdiutil", "detach", "-force", str(mount)], check=True, env=env, capture_output=True,
            )
        subprocess.Popen(
            ["/bin/bash", "-c", MAC_HELPER, "yaab-update", str(os.getpid()), str(target), str(stage)],
            env=env, start_new_session=True,
        )
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def download_and_install(asset: Asset, target: Path, progress: Progress, cancel: Event) -> None:
    directory = Path(mkdtemp(prefix="yaab-download-"))
    try:
        downloaded = directory / asset.name
        download_asset(asset, downloaded, progress, cancel)
        check_cancel(cancel)
        progress(100, tr("Installing Update…"))
        if sys.platform == "win32":
            launch_windows_installer(downloaded, target)
            # The installer helper owns the downloaded file once it has started.
            return
        if sys.platform == "linux":
            install_appimage(downloaded, target)
        elif sys.platform == "darwin":
            install_macos(downloaded, target)
        else:
            raise ValueError(tr("This installation cannot update itself."))
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise
    shutil.rmtree(directory, ignore_errors=True)
