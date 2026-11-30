import json
from math import pi, sin
from pathlib import Path
from struct import pack
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
import wave

from PySide6.QtGui import QImage

from yaab.audio import AudioSettings, audio_settings, export_book, import_tracks, run
from yaab.project import Book, Chapter, Track


def ignore_progress(*args):
    pass


class AudioTests(TestCase):
    def test_export_settings_respect_source_limits(self):
        tracks = [
            Track(Path("stereo.wav"), "stereo.wav", 1000, 48000, 2, None),
            Track(Path("mono.aac"), "mono.aac", 1000, 22050, 1, 44000),
        ]
        book = Book(quality="high", chapters=[Chapter("Chapter", tracks)])
        self.assertEqual(audio_settings(book), AudioSettings(22050, 1, 44000))
        book.quality = "small"
        self.assertEqual(audio_settings(book), AudioSettings(22050, 1, 32000))

    def test_export_includes_named_chapters_cover_and_audiobook_tag(self):
        with TemporaryDirectory() as temporary:
            directory = Path(temporary)
            workspace = directory / "workspace"
            workspace.mkdir()
            cancel = Event()
            source = directory / "1 Пролог.wav"
            with wave.open(str(source), "wb") as data:
                data.setparams((1, 2, 16000, 1600, "NONE", "not compressed"))
                data.writeframes(bytes(3200))
            tone = directory / "tone.wav"
            with wave.open(str(tone), "wb") as data:
                data.setparams((1, 2, 22050, 22050, "NONE", "not compressed"))
                samples = (round(4000 * sin(2 * pi * 440 * index / 22050)) for index in range(22050))
                data.writeframes(pack("<22050h", *samples))
            aac_files = [directory / "2 Розділ.m4a", directory / "10 Кінець.m4a"]
            for aac in aac_files:
                run("ffmpeg", [
                    "-v", "error", "-i", str(tone),
                    "-c:a", "aac", "-b:a", "48k", str(aac),
                ], cancel)

            chapters, errors = import_tracks(
                [aac_files[1], source, aac_files[0]], workspace, ignore_progress, cancel,
            )
            self.assertEqual(errors, [])
            self.assertEqual([chapter.title for chapter in chapters], ["1 Пролог", "2 Розділ", "10 Кінець"])
            chapters[1].tracks.extend(chapters.pop().tracks)
            chapters[0].title = "Пролог #1; початок"
            image = QImage(16, 16, QImage.Format.Format_RGB888)
            image.fill(0xff326480)
            cover = directory / "cover.jpg"
            self.assertTrue(image.save(str(cover)))
            book = Book("Назва", "Автор", cover=cover.read_bytes(), chapters=chapters)
            output = directory / "Книга.m4b"

            export_book(book, output, ignore_progress, cancel)
            info = json.loads(run("ffprobe", [
                "-v", "error", "-show_format", "-show_chapters", "-show_streams", "-of", "json", str(output),
            ], cancel))
            tags = info["format"]["tags"]
            self.assertEqual((tags["title"], tags["artist"], tags["media_type"]), ("Назва", "Автор", "2"))
            audio = next(stream for stream in info["streams"] if stream["codec_type"] == "audio")
            self.assertEqual((audio["codec_name"], audio["profile"], audio["sample_rate"], audio["channels"]),
                             ("aac", "LC", "16000", 1))
            bitrate_limit = min(track.bitrate for track in book.tracks if track.bitrate is not None)
            self.assertLessEqual(int(audio["bit_rate"]), bitrate_limit)
            self.assertTrue(any(stream["disposition"]["attached_pic"] for stream in info["streams"]))
            self.assertEqual([chapter["tags"]["title"] for chapter in info["chapters"]], ["Пролог #1; початок", "2 Розділ"])
            self.assertAlmostEqual(float(info["chapters"][1]["start_time"]), 0.1, places=3)
