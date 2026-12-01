# Yet Another Audiobook Builder

A desktop app built with Python and Qt 6.12.0 that turns individual audio recordings into an audiobook. It exports a single `.m4b` file with AAC-LC audio, embedded chapters, cover art, and book metadata.

## Build an audiobook

1. On the **Book** page, enter the title and author. You can also add the narrator, genre, and a cover image.
2. On the **Chapters** page, add audio files or drop them onto the window. FFmpeg reads MP3, AAC, M4A, WAV, FLAC, Ogg Vorbis, Opus, AIFF, and other formats. Each batch is sorted by filename in natural order, and each file starts as its own chapter.
3. Double-click a chapter title to rename it. Select adjacent chapters to merge them. Use the arrow buttons to reorder chapters or the files within a chapter.
4. On the **Export** page, choose a quality preset and create the M4B. The app displays the target settings before encoding. A single audio track uses a sample rate and channel count compatible with all sources. If any source is mono, the audiobook is mono. Lossy sources limit both the target and the actual average AAC bitrate. If the encoder exceeds that limit, the app tries again at a lower bitrate.
5. Use the **Project** menu to save a `.yaab` project. The ZIP container includes settings, chapters, cover art, and copies of the source audio. You can open it on another computer.

English is the default interface language. Choose **Language → Українська** to switch to Ukrainian. The app remembers your choice.

The app follows your system theme by default. Use the **Theme** menu to switch to Light or Dark, or select System again to follow changes to your system theme.

The app keeps working copies of the source audio in the system temporary directory. During export, it also creates temporary uncompressed audio next to the output file. Allow extra disk space for long books.

## Run from source

Install Python 3.15 and FFmpeg. Both `ffmpeg` and `ffprobe` must be on `PATH`.

```sh
python3.15 -m venv .venv
source .venv/bin/activate
python -m pip install .
python -m yaab
```

On Windows, create the environment with `py -3.15 -m venv .venv` and activate it in PowerShell with `.venv\Scripts\Activate.ps1`.

The Windows installer registers `.yaab` project files for the current user. Double-click a project in File Explorer to open it, or select **Yet Another Audiobook Builder** from **Open with** if Windows already uses another app for the extension.

On macOS, copy `YAAB.app` to **Applications** and open it once. Finder can then open `.yaab` projects with the app.

On Linux, keep the AppImage in a permanent location and choose **Project → Register .yaab Files** from the running AppImage. This adds YAAB to your desktop's **Open With** menu and makes it the default when there is no existing handler. Registration uses the desktop utilities `xdg-mime`, `update-mime-database`, and `update-desktop-database`. Register again if you move the AppImage.

## Tests

Run `python -m unittest discover -s tests -v` in the same environment. The suite covers project storage, export settings, M4B output, and language switching. It uses FFmpeg and FFprobe from `PATH` and runs the Qt interface offscreen.

## GitHub Actions builds

The **Build desktop packages** workflow runs on pushes and pull requests and can also be started manually. Download packages from the corresponding Actions run.

| Platform | Package |
| --- | --- |
| Windows x64 | Inno Setup installer |
| Linux x86-64 | AppImage |
| macOS 14+ on Apple silicon | DMG containing the arm64 app |

The packages include FFmpeg and FFprobe. The workflow builds them from the [FFmpeg 8.1.3 source](https://ffmpeg.org/download.html), includes the source archive with each artifact, runs the test suite, and smoke-tests the packaged app. The Windows and macOS packages are unsigned, and the macOS package is not notarized.

## Updates

The app checks for new versions at startup. You can also choose **Help → Check for Updates…**. The update dialog shows the release notes. In an installed build, select **Update and Restart** to download and install the matching package after its SHA-256 checksum has been verified. On macOS, run the app from a writable installation outside the mounted DMG. The release page is available for manual installation.

Set `__version__` in [`yaab/version.py`](yaab/version.py) to change the app version. To publish an update, push a three-part numeric tag that matches the version exactly, such as `0.1.1`. Once all platform builds pass, GitHub Actions publishes the packages on GitHub Releases.
