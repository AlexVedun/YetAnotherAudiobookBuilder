import os
from pathlib import Path
import subprocess
import sys

from yaab.updater import restart_environment


PROJECT_TYPE = "application/x-yaab-project"
DESKTOP_ID = "org.yaab.builder.desktop"


def appimage_path() -> Path | None:
    if sys.platform == "linux" and getattr(sys, "frozen", False) and os.environ.get("APPIMAGE"):
        path = Path(os.environ["APPIMAGE"]).resolve()
        if path.is_file():
            return path
    return None


def desktop_argument(value: str) -> str:
    # Exec has its own argument quoting in addition to desktop-entry value escaping.
    special = ("\\", '"', "$", chr(96))
    argument = "".join("\\" + char if char in special else char for char in value)
    argument = argument.replace("\\", "\\\\").replace("%", "%%")
    argument = argument.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
    return f'"{argument}"'


def register_project_files(appimage: Path) -> None:
    resources = Path(__file__).parent
    env = restart_environment()
    current = subprocess.check_output(
        ["xdg-mime", "query", "default", PROJECT_TYPE], text=True, env=env, timeout=15,
    )
    data = Path(os.environ.get("XDG_DATA_HOME", ""))
    if not data.is_absolute():
        data = Path.home() / ".local/share"
    applications = data / "applications"
    mime = data / "mime"
    icons = data / "icons/hicolor/256x256/apps"
    for directory in (applications, mime / "packages", icons):
        directory.mkdir(parents=True, exist_ok=True)

    desktop = (resources / "YAAB.desktop").read_text(encoding="utf-8")
    # Launchers may validate the first Exec token before expanding %% in arguments.
    script = desktop_argument('exec "$@"')
    command = f"/bin/sh -c {script} YAAB {desktop_argument(str(appimage))} %f"
    desktop = desktop.replace("Exec=YAAB %f", f"Exec={command}")
    (applications / DESKTOP_ID).write_text(desktop, encoding="utf-8")
    (icons / "yaab.png").write_bytes((resources / "icon.png").read_bytes())
    (mime / "packages/yaab.xml").write_bytes((resources / "yaab.xml").read_bytes())

    subprocess.run(["update-mime-database", str(mime)], check=True, env=env, timeout=15)
    subprocess.run(["update-desktop-database", str(applications)], check=True, env=env, timeout=15)
    if not current.strip():
        subprocess.run(["xdg-mime", "default", DESKTOP_ID, PROJECT_TYPE], check=True, env=env, timeout=15)
