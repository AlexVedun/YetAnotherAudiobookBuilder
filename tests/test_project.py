import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from zipfile import ZipFile

from yaab.project import Book, Cancelled, Chapter, Track, open_book, save_book


def ignore_progress(*args):
    pass


class ProjectTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)
        self.project = self.directory / "Audiobook.yaab"
        self.cancel = Event()

    def test_saved_book_contains_audio_cover_and_chapter_order(self):
        source = self.directory / "source.wav"
        source.write_bytes(b"test audio")
        track = Track(source, "Запис.wav", 2500, 44100, 1, None)
        book = Book("Книга", "Author", "Narrator", "Fiction", b"cover bytes", "high", [
            Chapter("Prologue", [track]), Chapter("Розділ 1", [track, track]),
        ])
        save_book(book, self.project, ignore_progress, self.cancel)
        source.unlink()

        reopened = open_book(self.project, self.directory, ignore_progress, self.cancel)

        self.assertEqual((reopened.title, reopened.author, reopened.narrator, reopened.genre),
                         (book.title, book.author, book.narrator, book.genre))
        self.assertEqual(reopened.quality, "high")
        self.assertEqual(reopened.cover, book.cover)
        self.assertEqual([chapter.title for chapter in reopened.chapters], ["Prologue", "Розділ 1"])
        self.assertEqual([len(chapter.tracks) for chapter in reopened.chapters], [1, 2])
        for actual in reopened.tracks:
            self.assertEqual(actual.path.read_bytes(), b"test audio")
            self.assertEqual(actual.name, "Запис.wav")

    def test_cancelled_save_preserves_previous_project(self):
        save_book(Book(title="Original"), self.project, ignore_progress, self.cancel)
        original = self.project.read_bytes()
        self.cancel.set()

        with self.assertRaises(Cancelled):
            save_book(Book(title="Replacement"), self.project, ignore_progress, self.cancel)

        self.assertEqual(self.project.read_bytes(), original)

    def test_rejects_unknown_project_version(self):
        with ZipFile(self.project, "w") as archive:
            archive.writestr("project.json", json.dumps({"version": 99}))

        with self.assertRaises(ValueError):
            open_book(self.project, self.directory, ignore_progress, self.cancel)
