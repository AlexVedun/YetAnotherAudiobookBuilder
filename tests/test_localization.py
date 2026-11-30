import ast
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtWidgets import QApplication

from yaab.app import Window
from yaab.i18n import set_language, tr
from yaab.project import Chapter, Track


class LocalizationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        set_language("en")

    def test_changing_language_preserves_current_project_and_remembers_choice(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "settings.ini")
            settings = QSettings(path, QSettings.Format.IniFormat)
            window = Window(settings)
            try:
                self.assertEqual(window.nav[1].text(), "Chapters")
                window.edit_field("title", "My draft")
                window.book.chapters = [Chapter("Intro", [Track(Path("intro.wav"), "intro.wav", 1000, 44100, 1, None)])]
                window.refresh((0, 0))
                window.navigate(1)
                window.menuBar().actions()[1].menu().actions()[1].trigger()

                self.assertEqual(window.nav[1].text(), "Розділи")
                self.assertEqual(window.tree.headerItem().text(1), "Тривалість")
                self.assertEqual(window.fields["title"].text(), "My draft")
                self.assertEqual(window.book.chapters[0].title, "Intro")
                self.assertEqual(window.pages.currentIndex(), 1)
                self.assertEqual(window.selected(), [(0, 0)])
                self.assertTrue(window.dirty)
                self.assertNotEqual(QCoreApplication.translate("QPlatformTheme", "Cancel"), "Cancel")

                settings.sync()
                self.assertEqual(QSettings(path, QSettings.Format.IniFormat).value("language"), "uk")
                window.change_language("en")
                self.assertEqual(window.nav[1].text(), "Chapters")
                self.assertEqual(QCoreApplication.translate("QPlatformTheme", "Cancel"), "Cancel")
            finally:
                window.dirty = False
                window.close()

    def test_unknown_language_falls_back_to_english(self):
        self.assertEqual(set_language("unknown"), "en")
        self.assertEqual(tr("Replace {filename}?", filename="book.yaab"), "Replace book.yaab?")

    def test_all_application_messages_have_ukrainian_entries_and_valid_placeholders(self):
        from yaab import app, audio, i18n, project, updater

        set_language("uk")
        for module in (app, audio, project, updater):
            syntax = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
            for node in ast.walk(syntax):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "tr":
                    continue
                source = ast.literal_eval(node.args[0])
                with self.subTest(source=source):
                    self.assertIn(source, i18n._UKRAINIAN)
                    values = {keyword.arg: 1 for keyword in node.keywords}
                    self.assertTrue(tr(source, **values))
