from dataclasses import dataclass
from fractions import Fraction
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from uuid import uuid4

from yaab.i18n import tr
from yaab.project import Book, Cancelled, Chapter, Progress, Track, check_cancel, copy_stream


def binary(name: str) -> str:
    if getattr(sys, "frozen", False):
        suffix = ".exe" if os.name == "nt" else ""
        bundled = Path(sys._MEIPASS) / "ffmpeg" / (name + suffix)
        if bundled.is_file():
            return str(bundled)
    path = shutil.which(name)
    if path:
        return path
    raise RuntimeError(tr("{name} was not found. Install FFmpeg and add it to PATH.", name=name))


def run(name: str, arguments: list[str], cancel: Event, progress=None) -> bytes:
    check_cancel(cancel)
    command = [binary(name), *arguments]
    # Files keep output draining while allowing cancellation on every platform.
    with TemporaryDirectory(prefix="yaab-process-") as directory:
        log = Path(directory) / "stdout"
        with log.open("wb") as writer, log.open("rb") as output, (log.parent / "stderr").open("w+b") as errors:
            return run_process(command, writer, output, errors, cancel, progress)


def run_process(command, writer, output, errors, cancel, progress):
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=writer, stderr=errors,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    ) as process:
        offset = 0
        while process.poll() is None:
            if cancel.wait(0.15):
                process.kill()
                raise Cancelled
            if progress:
                output.seek(offset)
                lines = output.read()
                complete = lines.rfind(b"\n") + 1
                offset += complete
                progress(lines[:complete])
        check_cancel(cancel)
        if process.returncode:
            errors.seek(max(0, errors.seek(0, os.SEEK_END) - 4000))
            detail = errors.read().decode("utf-8", errors="replace").strip()
            raise RuntimeError(detail or tr("{name} exited with code {code}.", name=Path(command[0]).name, code=process.returncode))
        output.seek(0)
        return output.read()


def probe(path: Path, cancel: Event) -> tuple[dict, dict]:
    data = json.loads(run("ffprobe", [
        "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels,duration,duration_ts,time_base,bit_rate:format=duration",
        "-of", "json", str(path),
    ], cancel))
    if not data.get("streams"):
        raise ValueError(tr("The file contains no audio track."))
    return data["streams"][0], data.get("format", {})


def measure_bitrate(path: Path, seconds: float, cancel: Event) -> int:
    packets = run("ffprobe", [
        "-v", "error", "-protocol_whitelist", "file,pipe", "-select_streams", "a:0",
        "-show_entries", "packet=size", "-of", "csv=p=0", str(path),
    ], cancel)
    sizes = (line.split(b",", 1)[0] for line in packets.splitlines())
    return round(sum(int(size) for size in sizes if size.isdigit()) * 8 / seconds)


def natural_key(path: Path) -> list:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", path.name.casefold())]


def import_tracks(paths: list[Path], workspace: Path, progress: Progress, cancel: Event):
    chapters, errors, staged = [], [], []
    try:
        for index, path in enumerate(sorted(paths, key=natural_key)):
            check_cancel(cancel)
            progress(index * 100 // len(paths), path.name)
            target = workspace / uuid4().hex
            staged.append(target)
            try:
                with path.open("rb") as source, target.open("wb") as output:
                    copy_stream(source, output, cancel)
                stream, container = probe(target, cancel)
                seconds = float(stream.get("duration") or container.get("duration") or 0)
                rate, channels = int(stream["sample_rate"]), int(stream["channels"])
                if seconds <= 0 or rate <= 0 or channels <= 0:
                    raise ValueError(tr("Could not determine the audio properties."))
                codec = stream["codec_name"]
                bitrate = None
                lossless = codec in {"alac", "flac", "wavpack", "ape", "tta", "shorten", "tak", "wmalossless"}
                if not lossless and not codec.startswith("pcm_"):
                    value = stream.get("bit_rate", "")
                    bitrate = int(value) if value.isdigit() and int(value) > 0 else measure_bitrate(target, seconds, cancel)
                    if not bitrate:
                        raise ValueError(tr("Could not determine the bitrate."))
                track = Track(target, path.name, max(1, round(seconds * 1000)), rate, channels, bitrate)
                chapters.append(Chapter(path.stem, [track]))
            except (KeyError, OSError, ValueError, RuntimeError) as error:
                target.unlink(missing_ok=True)
                errors.append(f"{path.name} — {error}")
        check_cancel(cancel)
        return chapters, errors
    except BaseException:
        for target in staged:
            target.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class AudioSettings:
    rate: int
    channels: int
    bitrate: int


def source_bitrate_ceiling(tracks: list[Track]) -> int | None:
    return min((track.bitrate for track in tracks if track.bitrate is not None), default=None)


def audio_settings(book: Book) -> AudioSettings:
    tracks = book.tracks
    rates = (7350, 8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)
    source_rate = min(track.sample_rate for track in tracks)
    rate = max((rate for rate in rates if rate <= source_rate), default=0)
    if not rate:
        raise ValueError(tr("The source sample rate is below the AAC minimum (7350 Hz)."))
    channels = min(2, min(track.channels for track in tracks))
    levels = (32000, 48000, 64000) if channels == 1 else (64000, 96000, 128000)
    target = dict(zip(("small", "balanced", "high"), levels))[book.quality]
    ceiling = source_bitrate_ceiling(tracks)
    return AudioSettings(rate, channels, min(target, ceiling or target, 6 * rate * channels))


def escape_metadata(value: str) -> str:
    escaped = re.sub(r"([\\=;#\n])", r"\\\1", value.replace("\r", "").replace("\0", ""))
    # FFmetadata treats a newline immediately after a backslash as a continuation.
    return escaped + " " if escaped.endswith("\\") else escaped


def export_book(book: Book, path: Path, notify: Progress, cancel: Event) -> None:
    if not book.title.strip() or not book.author.strip() or not book.tracks:
        raise ValueError(tr("Enter a title and author, and add audio files."))
    settings = audio_settings(book)
    sources = ["ffconcat version 1.0"]
    metadata = [";FFMETADATA1"]
    samples = 0
    duration = sum(track.duration_ms for track in book.tracks)
    completed = 0
    ffmpeg = ["-v", "error", "-xerror", "-nostdin", "-y", "-protocol_whitelist", "file,pipe"]
    with TemporaryDirectory(prefix=".yaab-", dir=path.parent) as directory:
        workspace = Path(directory)
        for chapter in book.chapters:
            start = samples
            for track in chapter.tracks:
                percent = min(48, 48 * completed // duration)
                notify(percent, tr("Preparing Audio · {name}", name=track.name))
                name = f"{len(sources):06d}.wav"
                intermediate = workspace / name
                run("ffmpeg", [
                    *ffmpeg, "-i", str(track.path), "-map", "0:a:0", "-map_metadata", "-1",
                    "-map_chapters", "-1", "-c:a", "pcm_s24le", "-rf64", "auto",
                    "-ar", str(settings.rate), "-ac", str(settings.channels), str(intermediate),
                ], cancel)
                stream, _ = probe(intermediate, cancel)
                count = int(Fraction(stream["time_base"]) * int(stream["duration_ts"]) * settings.rate)
                if count <= 0:
                    raise ValueError(tr("{name} contains no audio samples.", name=track.name))
                samples += count
                completed += track.duration_ms
                sources.append(f"file {name}")
            metadata.extend([
                "[CHAPTER]", f"TIMEBASE=1/{settings.rate}", f"START={start}", f"END={samples}",
                f"title={escape_metadata(chapter.title)}",
            ])
        concat = workspace / "audio.ffconcat"
        chapters = workspace / "chapters.ffmeta"
        concat.write_text("\n".join(sources) + "\n", encoding="utf-8")
        chapters.write_text("\n".join(metadata) + "\n", encoding="utf-8")
        arguments = [*ffmpeg, "-f", "concat", "-safe", "1", "-i", str(concat), "-f", "ffmetadata", "-i", str(chapters)]
        maps = ["-map", "0:a:0", "-map_metadata", "1", "-map_chapters", "1"]
        if book.cover:
            cover = workspace / "cover.jpg"
            cover.write_bytes(book.cover)
            arguments.extend(["-i", str(cover)])
            maps.extend(["-map", "2:v:0", "-c:v", "copy", "-disposition:v:0", "attached_pic"])
        tags = {
            "title": book.title.strip(), "album": book.title.strip(), "artist": book.author.strip(),
            "album_artist": book.author.strip(), "composer": book.narrator.strip(),
            "genre": book.genre.strip(), "media_type": "2",
        }
        temporary = workspace / "book.m4b"
        notify(49, tr("Encoding AAC"))
        def encoding_progress(lines: bytes) -> None:
            for line in lines.splitlines():
                if line.startswith(b"out_time_us=") and line[12:].isdigit():
                    percent = 49 + min(50, int(line[12:]) * settings.rate * 50 // (samples * 1000000))
                    notify(percent, tr("Encoding AAC"))

        bitrate = settings.bitrate
        ceiling = source_bitrate_ceiling(book.tracks)
        for attempt in range(3):
            run("ffmpeg", [
                *arguments, *maps, "-c:a", "aac", "-profile:a", "aac_low", "-b:a", str(bitrate),
                "-af", "asetpts=N/SR/TB",
                *[item for key, value in tags.items() if value for item in ("-metadata", f"{key}={value}")],
                "-movflags", "+faststart", "-progress", "pipe:1", "-nostats", "-f", "ipod", str(temporary),
            ], cancel, encoding_progress)
            if ceiling is None:
                break
            stream, _ = probe(temporary, cancel)
            actual = int(stream.get("bit_rate", 0))
            if 0 < actual <= ceiling:
                break
            if not actual or attempt == 2 or bitrate <= 1:
                raise ValueError(tr("The AAC encoder could not stay within the source bitrate."))
            bitrate = max(1, bitrate * ceiling * 98 // (actual * 100))
            notify(49, tr("Encoding Again at a Lower Bitrate"))
        check_cancel(cancel)
        temporary.replace(path)
        notify(100, tr("Done"))
