from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import BinaryIO, Callable
from zipfile import ZipFile, ZIP_STORED

from yaab.i18n import tr


Progress = Callable[[int, str], None]
QUALITIES = ("small", "balanced", "high")
COVER_LIMIT = 8 * 1024 * 1024


class Cancelled(Exception):
    pass


def check_cancel(cancel: Event) -> None:
    if cancel.is_set():
        raise Cancelled


def copy_stream(source: BinaryIO, destination: BinaryIO, cancel: Event) -> None:
    while data := source.read(1024 * 1024):
        check_cancel(cancel)
        destination.write(data)


@dataclass(frozen=True)
class Track:
    path: Path
    name: str
    duration_ms: int
    sample_rate: int
    channels: int
    bitrate: int | None


@dataclass
class Chapter:
    title: str
    tracks: list[Track]

    @property
    def duration_ms(self) -> int:
        return sum(track.duration_ms for track in self.tracks)


@dataclass
class Book:
    title: str = ""
    author: str = ""
    narrator: str = ""
    genre: str = ""
    cover: bytes | None = None
    quality: str = "balanced"
    chapters: list[Chapter] = field(default_factory=list)

    @property
    def tracks(self) -> list[Track]:
        return [track for chapter in self.chapters for track in chapter.tracks]


def save_book(book: Book, path: Path, progress: Progress, cancel: Event) -> None:
    manifest = {key: getattr(book, key) for key in ("title", "author", "narrator", "genre", "quality")}
    manifest.update(version=1, chapters=[])
    total = len(book.tracks)
    index = 0
    with TemporaryDirectory(prefix=".yaab-", dir=path.parent) as directory:
        temporary = Path(directory) / "project.zip"
        with ZipFile(temporary, "w", compression=ZIP_STORED) as archive:
            if book.cover:
                archive.writestr("cover.jpg", book.cover)
            for chapter in book.chapters:
                tracks = []
                for track in chapter.tracks:
                    progress(index * 100 // total, track.name)
                    entry = f"audio/{index:06d}"
                    with track.path.open("rb") as source, archive.open(entry, "w", force_zip64=True) as target:
                        copy_stream(source, target, cancel)
                    tracks.append(dict(asdict(track), path=entry))
                    index += 1
                manifest["chapters"].append(dict(title=chapter.title, tracks=tracks))
            archive.writestr("project.json", json.dumps(manifest, ensure_ascii=False))
        check_cancel(cancel)
        temporary.replace(path)


def open_book(path: Path, workspace: Path, progress: Progress, cancel: Event) -> Book:
    with ZipFile(path) as archive:
        if archive.getinfo("project.json").file_size > 32 * 1024 * 1024:
            raise ValueError(tr("The project manifest is too large."))
        manifest = json.loads(archive.read("project.json"))
        if manifest["version"] != 1:
            raise ValueError(tr("This project version is unsupported."))
        book = Book(**{key: manifest[key] for key in ("title", "author", "narrator", "genre", "quality")})
        if book.quality not in QUALITIES or any(
            not isinstance(getattr(book, key), str) for key in ("title", "author", "narrator", "genre")
        ):
            raise ValueError(tr("Invalid book settings."))
        if "cover.jpg" in archive.namelist():
            if archive.getinfo("cover.jpg").file_size > COVER_LIMIT:
                raise ValueError(tr("The cover image is too large."))
            book.cover = archive.read("cover.jpg")
        total = sum(len(chapter["tracks"]) for chapter in manifest["chapters"])
        index = 0
        for chapter in manifest["chapters"]:
            if not isinstance(chapter["title"], str) or not chapter["tracks"]:
                raise ValueError(tr("Invalid chapter data."))
            tracks = []
            for item in chapter["tracks"]:
                check_cancel(cancel)
                entry = f"audio/{index:06d}"
                target = workspace / f"track-{index:06d}"
                track = Track(**dict(item, path=target))
                if item["path"] != entry or not isinstance(track.name, str) or any(
                    type(value) is not int or value <= 0
                    for value in (track.duration_ms, track.sample_rate, track.channels)
                ) or (track.bitrate is not None and (type(track.bitrate) is not int or track.bitrate <= 0)):
                    raise ValueError(tr("Invalid audio file data."))
                progress(index * 100 // total, track.name)
                with archive.open(entry) as source, target.open("wb") as output:
                    copy_stream(source, output, cancel)
                tracks.append(track)
                index += 1
            book.chapters.append(Chapter(chapter["title"], tracks))
        check_cancel(cancel)
        return book
