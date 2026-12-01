import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication

from yaab.app import Window


class ThemeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = str(Path(temporary.name) / "settings.ini")
        self.settings = QSettings(self.path, QSettings.Format.IniFormat)
        self.window = Window(self.settings)
        self.addCleanup(self.window.close)
        self.addCleanup(self.window.change_theme, "system")
        self.role = QPalette.ColorRole.Window
        self.system_color = self.app.palette().color(self.role)

    def is_dark(self):
        return self.app.palette().color(self.role).lightnessF() < 0.5

    def test_switching_theme_updates_the_palette_and_persists_the_choice(self):
        theme_menu = next(action.menu() for action in self.window.menuBar().actions() if action.text() == "Theme")
        system, light, dark = theme_menu.actions()
        self.assertTrue(system.isChecked())

        dark.trigger()
        self.assertTrue(dark.isChecked())
        self.assertTrue(self.is_dark())
        self.settings.sync()
        self.assertEqual(QSettings(self.path, QSettings.Format.IniFormat).value("theme"), "dark")

        light.trigger()
        self.assertFalse(self.is_dark())
        system.trigger()
        self.assertEqual(self.app.palette().color(self.role), self.system_color)

    def test_system_color_scheme_updates_an_open_window(self):
        hints = self.app.styleHints()
        with patch.object(hints, "colorScheme", return_value=Qt.ColorScheme.Dark) as current_scheme:
            hints.colorSchemeChanged.emit(Qt.ColorScheme.Dark)
            self.app.processEvents()
            self.assertTrue(self.is_dark())

            current_scheme.return_value = Qt.ColorScheme.Light
            hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
            self.app.processEvents()
            self.assertFalse(self.is_dark())
        self.assertEqual(self.window.theme, "system")
