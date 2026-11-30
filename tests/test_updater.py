from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from yaab.project import Cancelled
from yaab.updater import ASSETS, RELEASES, Asset, download_asset, install_appimage, parse_release


class UpdaterTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.file = self.directory / ASSETS["linux"]
        self.content = b"verified update"
        self.digest = sha256(self.content).hexdigest()
        self.url = f"{RELEASES}/download/1.10.0/{self.file.name}"
        self.asset = Asset(self.file.name, self.url, len(self.content), self.digest)
        self.release = {
            "tag_name": "1.10.0",
            "assets": [
                {
                    "name": self.file.name,
                    "browser_download_url": self.url,
                    "size": len(self.content),
                    "digest": f"sha256:{self.digest}",
                }
            ],
        }
        self.cancel = Event()
        self.progress = []

    def parse(self, current="1.9.0", platform="linux"):
        return parse_release(json.dumps(self.release).encode(), current, platform)

    def notify(self, percent, message):
        self.progress.append(percent)

    def test_selects_newer_stable_release_and_exact_platform_package(self):
        self.assertEqual(self.parse().asset, self.asset)
        self.assertIsNone(self.parse(platform="win32").asset)
        self.assertIsNone(self.parse(current="1.10.0"))
        self.assertIsNone(self.parse(current="1.11.0"))
        self.release["prerelease"] = True
        self.assertIsNone(self.parse())

    def test_refuses_untrusted_asset_but_retains_release_page(self):
        self.release["assets"][0]["browser_download_url"] = f"https://example.com/{self.file.name}"
        release = self.parse()
        self.assertIsNone(release.asset)
        self.assertEqual(release.url, f"{RELEASES}/tag/1.10.0")
        self.release["assets"][0]["browser_download_url"] = self.url
        self.release["assets"][0]["digest"] = None
        self.assertIsNone(self.parse().asset)

    def test_ignores_v_prefixed_release_tag(self):
        self.release["tag_name"] = "v1.10.0"
        self.assertIsNone(self.parse())

    def test_download_checks_size_and_digest(self):
        with patch("yaab.updater.urlopen", return_value=BytesIO(self.content)):
            download_asset(self.asset, self.file, self.notify, self.cancel)
        self.assertEqual(self.file.read_bytes(), self.content)
        self.assertEqual(self.progress[-1], 99)
        self.file.unlink()
        for invalid in (self.content[:-1], b"x" * len(self.content), self.content + b"x"):
            with self.subTest(content=invalid):
                with patch("yaab.updater.urlopen", return_value=BytesIO(invalid)):
                    with self.assertRaises(ValueError):
                        download_asset(self.asset, self.file, self.notify, self.cancel)
                self.file.unlink()

    def test_cancelled_download_does_not_install(self):
        self.cancel.set()
        with patch("yaab.updater.urlopen", return_value=BytesIO(self.content)) as open_url:
            with self.assertRaises(Cancelled):
                download_asset(self.asset, self.file, self.notify, self.cancel)
        open_url.assert_not_called()
        self.assertFalse(self.file.exists())

    def test_replaces_appimage_and_resets_runtime_environment(self):
        target = self.directory / "My Audiobook Builder.AppImage"
        target.write_bytes(b"old")
        self.file.write_bytes(self.content)
        with patch.dict(os.environ, {"APPIMAGE": str(target), "APPDIR": "/tmp/old-mount"}):
            with patch("yaab.updater.subprocess.Popen") as launch:
                install_appimage(self.file, target)
        self.assertEqual(target.read_bytes(), self.content)
        self.assertEqual(launch.call_args.args, ([str(target)],))
        self.assertNotIn("APPIMAGE", launch.call_args.kwargs["env"])
        self.assertEqual(launch.call_args.kwargs["env"]["PYINSTALLER_RESET_ENVIRONMENT"], "1")

    def test_restores_appimage_when_launch_fails(self):
        target = self.directory / "installed.AppImage"
        target.write_bytes(b"old")
        self.file.write_bytes(self.content)
        with patch("yaab.updater.subprocess.Popen", side_effect=OSError("test failure")):
            with self.assertRaises(OSError):
                install_appimage(self.file, target)
        self.assertEqual(target.read_bytes(), b"old")
