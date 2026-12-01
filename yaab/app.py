import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Event
import wave

from PySide6.QtCore import (
    QByteArray, QBuffer, QCoreApplication, QEvent, QIODevice, QLibraryInfo, QSettings, QSize, QThread, QTimer, QTranslator, QUrl, Qt, Signal,
)
from PySide6.QtGui import QActionGroup, QDesktopServices, QIcon, QImage, QImageReader, QKeySequence, QPalette, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QStyle, QStyledItemDelegate, QStyleOptionFrame, QTabWidget, QToolButton, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout, QWidget,
)

from yaab.audio import audio_settings, export_book, import_tracks, run
from yaab.file_association import appimage_path, register_project_files
from yaab.i18n import LANGUAGES, set_language, tr
from yaab.project import Book, Cancelled, Chapter, QUALITIES, open_book, save_book
from yaab.theme import COLOR_SCHEMES, theme_palette
from yaab.updater import LATEST_RELEASE, download_and_install, parse_release, stable_version, update_target
from yaab.version import __version__


APP_NAME = "Yet Another Audiobook Builder"
ICON = Path(__file__).with_name("icon.png")
ROLE = Qt.ItemDataRole.UserRole
AUDIO_EXTENSIONS = "(*.mp3 *.m4a *.m4b *.aac *.wav *.wave *.flac *.ogg *.oga *.opus *.aif *.aiff *.wma *.alac *.mka *.mp4 *.wv)"


def time_text(milliseconds):
    seconds = milliseconds // 1000
    return f"{seconds // 3600}:{seconds // 60 % 60:02}:{seconds % 60:02}"


def label(text):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def button(text, slot):
    widget = QPushButton(text)
    widget.clicked.connect(slot)
    return widget


class Application(QApplication):
    window = None
    starting_project = None

    def event(self, event):
        if event.type() == QEvent.Type.FileOpen:
            filename = event.file() or event.url().toLocalFile()
            if filename and Path(filename).suffix.lower() == ".yaab":
                path = Path(filename)
                if self.window is None:
                    self.starting_project = path
                else:
                    self.window.request_project(path)
                return True
        return super().event(event)


class Job(QThread):
    progress = Signal(int, str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task
        self.cancel = Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.task(self.progress.emit, self.cancel)
        except Exception as error:
            self.error = error


class JobDialog(QDialog):
    def __init__(self, title, job, parent):
        super().__init__(parent)
        self.job = job
        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        self.message = label(title)
        self.message.setWordWrap(True)
        self.bar = QProgressBar()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        buttons.rejected.connect(self.reject)
        for widget in (self.message, self.bar, buttons):
            layout.addWidget(widget)
        job.progress.connect(self.update_progress)

    def update_progress(self, value, message):
        if not self.job.cancel.is_set():
            self.bar.setValue(value)
            self.message.setText(message)
            if value == 100:
                self.cancel_button.setEnabled(False)

    def reject(self):
        if not self.cancel_button.isEnabled():
            return
        self.job.cancel.set()
        self.message.setText(tr("Cancelling…"))
        self.cancel_button.setEnabled(False)


class ChapterTitleDelegate(QStyledItemDelegate):
    def createEditor(self, parent, option, index):
        if index.column() == 0 and not index.parent().isValid():
            return super().createEditor(parent, option, index)
        return None

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        if index.column() == 0 and not index.parent().isValid():
            widget = option.widget
            style = widget.style() if widget else QApplication.style()
            frame = QStyleOptionFrame()
            if widget:
                frame.initFrom(widget)
            frame.lineWidth = style.pixelMetric(QStyle.PixelMetric.PM_DefaultFrameWidth, frame, widget)
            # Reserve the vertical margins and frame used by the native line editor.
            text_size = QSize(0, option.fontMetrics.height() + 2)
            editor_size = style.sizeFromContents(QStyle.ContentsType.CT_LineEdit, frame, text_size, widget)
            size.setHeight(max(size.height(), editor_size.height()))
        return size


class ChapterTree(QTreeWidget):
    files_dropped = Signal(list)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QTreeWidget.EditTrigger.DoubleClicked | QTreeWidget.EditTrigger.EditKeyPressed)
        self.setItemDelegate(ChapterTitleDelegate(self))
        self.setHeaderLabels([tr("Chapter / audio file"), tr("Duration")])
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)
            event.acceptProposedAction()


class Window(QMainWindow):
    def __init__(self, settings=None):
        super().__init__()
        self.book = Book()
        self.workspace = TemporaryDirectory(prefix="yaab-project-")
        self.path = None
        self.dirty = False
        self.job = None
        self.pending_project = None
        self.confirming_project = False
        self.network = QNetworkAccessManager(self)
        self.update_reply = None
        self.pending_update = None
        self.settings = settings if settings is not None else QSettings("YAAB", APP_NAME)
        theme = self.settings.value("theme", "system", type=str)
        self.theme = theme if theme in COLOR_SCHEMES else "system"
        self.using_theme_palette = False
        self.theme_timer = QTimer(self)
        self.theme_timer.setSingleShot(True)
        self.theme_timer.timeout.connect(self.sync_palette)
        QApplication.styleHints().colorSchemeChanged.connect(self.schedule_palette_sync)
        self.apply_theme()
        self.qt_translator = QTranslator(self)
        self.apply_language(self.settings.value("language", "en", type=str))
        self.resize(900, 620)
        self.setWindowIcon(QIcon(str(ICON)))
        self.build_ui()

    def change_theme(self, theme):
        self.theme = theme
        self.settings.setValue("theme", theme)
        self.apply_theme()

    def apply_theme(self):
        QApplication.styleHints().setColorScheme(COLOR_SCHEMES[self.theme])
        self.sync_palette()

    def schedule_palette_sync(self):
        # Qt updates its platform palette after emitting colorSchemeChanged.
        self.theme_timer.start(0)

    def sync_palette(self):
        app = QApplication.instance()
        if self.using_theme_palette:
            palette = QPalette()
            palette.setResolveMask(0)
            app.setPalette(palette)
            self.using_theme_palette = False

        scheme = COLOR_SCHEMES[self.theme]
        if scheme == Qt.ColorScheme.Unknown:
            scheme = app.styleHints().colorScheme()
        if scheme == Qt.ColorScheme.Unknown:
            return
        is_dark = app.palette().color(QPalette.ColorRole.Window).lightnessF() < 0.5
        if is_dark != (scheme == Qt.ColorScheme.Dark):
            app.setPalette(theme_palette(scheme))
            self.using_theme_palette = True

    def apply_language(self, language):
        self.language = set_language(language)
        app = QApplication.instance()
        app.removeTranslator(self.qt_translator)
        if self.language == "uk":
            bundled = Path(__file__).with_name("qtbase_uk.qm")
            qt_data = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
            if self.qt_translator.load(str(bundled)) or self.qt_translator.load("qtbase_uk", str(qt_data)):
                app.installTranslator(self.qt_translator)

    def change_language(self, language):
        if language == self.language or self.job:
            return
        page = self.pages.currentIndex()
        selected = self.selected()
        expanded = [
            index for index in range(self.tree.topLevelItemCount())
            if self.tree.topLevelItem(index).isExpanded()
        ]
        self.apply_language(language)
        self.settings.setValue("language", self.language)
        self.build_ui()
        self.navigate(page)
        for index in expanded:
            self.tree.topLevelItem(index).setExpanded(True)
        for index, track in selected:
            item = self.tree.topLevelItem(index)
            (item if track == -1 else item.child(track)).setSelected(True)

    def build_ui(self):
        self.setup_menus()
        self.pages = QTabWidget()
        self.pages.addTab(self.book_page(), tr("Book"))
        self.pages.addTab(self.chapters_page(), tr("Chapters"))
        self.pages.addTab(self.export_page(), tr("Export"))
        self.setCentralWidget(self.pages)
        self.setAcceptDrops(True)
        self.refresh()

    def setup_menus(self):
        menu_bar = self.menuBar()
        menus = [action.menu() for action in menu_bar.actions()]
        menu_bar.clear()
        for old_menu in menus:
            old_menu.deleteLater()
        menu = menu_bar.addMenu(tr("Project"))
        for name, shortcut, callback in (
            (tr("New"), QKeySequence.StandardKey.New, self.new_project),
            (tr("Open…"), QKeySequence.StandardKey.Open, self.choose_project),
            (tr("Save"), QKeySequence.StandardKey.Save, self.save_project),
            (tr("Save As…"), QKeySequence.StandardKey.SaveAs, self.save_as),
        ):
            action = menu.addAction(name)
            action.setShortcuts(shortcut)
            action.triggered.connect(callback)
        if appimage_path():
            menu.addSeparator()
            menu.addAction(tr("Register .yaab Files"), self.register_file_association)
        languages = menu_bar.addMenu(tr("Language"))
        group = QActionGroup(languages)
        for code, title in LANGUAGES.items():
            action = languages.addAction(title)
            action.setCheckable(True)
            action.setChecked(code == self.language)
            group.addAction(action)
            action.triggered.connect(lambda checked, code=code: self.change_language(code))
        themes = menu_bar.addMenu(tr("Theme"))
        theme_group = QActionGroup(themes)
        for code, title in (("system", tr("System")), ("light", tr("Light")), ("dark", tr("Dark"))):
            action = themes.addAction(title)
            action.setCheckable(True)
            action.setChecked(code == self.theme)
            theme_group.addAction(action)
            action.triggered.connect(lambda checked, code=code: self.change_theme(code))
        help_menu = menu_bar.addMenu(tr("Help"))
        help_menu.addAction(tr("Check for Updates…"), lambda: self.check_updates(manual=True))

    def check_updates(self, manual=False):
        if self.update_reply is not None:
            return
        request = QNetworkRequest(QUrl(LATEST_RELEASE))
        request.setTransferTimeout(5000)
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setRawHeader(b"User-Agent", f"YAAB/{__version__}".encode("ascii"))
        reply = self.network.get(request)
        self.update_reply = reply
        reply.finished.connect(lambda: self.update_checked(reply, manual))

    def update_checked(self, reply, manual):
        self.update_reply = None
        reply.deleteLater()
        try:
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if status == 404:
                release = None
            elif reply.error() == QNetworkReply.NetworkError.NoError:
                release = parse_release(bytes(reply.readAll()), __version__, sys.platform)
            else:
                raise RuntimeError(reply.errorString())
        except (RuntimeError, ValueError, AttributeError, TypeError) as error:
            if manual:
                self.show_error(tr("Could Not Check for Updates"), str(error))
            return
        if release:
            self.pending_update = release
            self.show_pending_update()
        elif manual:
            QMessageBox.information(self, tr("Check for Updates"), tr("No newer release is available."))

    def show_pending_update(self):
        if self.job or self.pending_update is None:
            return
        release, self.pending_update = self.pending_update, None
        target = update_target()
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Update Available"))
        dialog.resize(520, 360)
        layout = QVBoxLayout(dialog)
        summary = label(tr("Version {latest} is available. You are using {current}.",
                           latest=release.version, current=__version__))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        notes = QPlainTextEdit()
        notes.setReadOnly(True)
        notes.setPlainText(release.notes or tr("No release notes were provided."))
        layout.addWidget(notes)
        actions = QDialogButtonBox()
        if release.asset and target:
            actions.addButton(tr("Update and Restart"), QDialogButtonBox.ButtonRole.AcceptRole)
            actions.accepted.connect(dialog.accept)
        release_page = actions.addButton(tr("Open Release Page"), QDialogButtonBox.ButtonRole.ActionRole)
        release_page.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(release.url)))
        actions.addButton(tr("Later"), QDialogButtonBox.ButtonRole.RejectRole)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        dialog.deleteLater()
        if accepted and self.confirm_discard():
            def restart(_):
                self.dirty = False
                self.close()

            self.start_job(
                tr("Updating Application"),
                lambda notify, cancel: download_and_install(release.asset, target, notify, cancel),
                restart,
            )

    def book_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        body = QHBoxLayout()
        cover_column = QVBoxLayout()
        self.cover = label(tr("Cover"))
        self.cover.setFrameShape(QFrame.Shape.StyledPanel)
        self.cover.setFrameShadow(QFrame.Shadow.Sunken)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(216, 270)
        cover_column.addWidget(self.cover)
        cover_column.addWidget(button(tr("Choose Cover…"), self.choose_cover))
        self.remove_cover_button = button(tr("Remove Cover"), self.remove_cover)
        cover_column.addWidget(self.remove_cover_button)
        cover_column.addStretch()
        body.addLayout(cover_column)
        form = QFormLayout()
        self.fields = {}
        for key, caption in (("title", tr("Title")), ("author", tr("Author")), ("narrator", tr("Narrator")), ("genre", tr("Genre"))):
            field = QLineEdit()
            field.textEdited.connect(lambda value, key=key: self.edit_field(key, value))
            self.fields[key] = field
            form.addRow(caption, field)
        body.addLayout(form, 1)
        layout.addLayout(body)
        layout.addStretch()
        layout.addWidget(button(tr("Go to Chapters"), lambda: self.navigate(1)), 0, Qt.AlignmentFlag.AlignRight)
        return page

    def chapters_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        tools = QHBoxLayout()
        tools.addWidget(button(tr("Add Files…"), self.choose_audio))
        self.merge_button = button(tr("Merge"), self.merge)
        self.merge_button.setToolTip(tr("Select adjacent chapters."))
        self.split_button = button(tr("Ungroup"), self.split)
        self.remove_button = button(tr("Remove"), self.remove_tracks)
        self.up_button = QToolButton()
        self.up_button.setArrowType(Qt.ArrowType.UpArrow)
        self.up_button.setToolTip(tr("Move Up"))
        self.up_button.setAccessibleName(self.up_button.toolTip())
        self.up_button.clicked.connect(lambda: self.move(-1))
        self.down_button = QToolButton()
        self.down_button.setArrowType(Qt.ArrowType.DownArrow)
        self.down_button.setToolTip(tr("Move Down"))
        self.down_button.setAccessibleName(self.down_button.toolTip())
        self.down_button.clicked.connect(lambda: self.move(1))
        for widget in (self.merge_button, self.split_button, self.remove_button, self.up_button, self.down_button):
            tools.addWidget(widget)
        tools.addStretch()
        layout.addLayout(tools)
        self.tree = ChapterTree()
        self.tree.files_dropped.connect(self.add_audio)
        self.tree.itemChanged.connect(self.rename_chapter)
        self.tree.itemSelectionChanged.connect(self.update_actions)
        layout.addWidget(self.tree, 1)
        self.chapter_hint = label("")
        self.chapter_hint.setWordWrap(True)
        layout.addWidget(self.chapter_hint)
        layout.addWidget(button(tr("Go to Export"), lambda: self.navigate(2)), 0, Qt.AlignmentFlag.AlignRight)
        return page

    def export_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.summary = label("")
        self.summary.setWordWrap(True)
        self.quality = QComboBox()
        self.quality.addItems([tr("Compact"), tr("Balanced"), tr("High")])
        self.quality.currentIndexChanged.connect(self.change_quality)
        self.parameters = label("")
        self.parameters.setWordWrap(True)
        form.addRow(tr("Book"), self.summary)
        form.addRow(tr("Quality"), self.quality)
        form.addRow(tr("Output Settings"), self.parameters)
        layout.addLayout(form)
        layout.addStretch()
        self.export_button = button(tr("Create M4B…"), self.choose_export)
        layout.addWidget(self.export_button, 0, Qt.AlignmentFlag.AlignRight)
        return page

    def navigate(self, index):
        self.pages.setCurrentIndex(index)

    def edit_field(self, key, value):
        setattr(self.book, key, value)
        self.changed()

    def change_quality(self, index):
        self.book.quality = QUALITIES[index]
        self.changed()

    def changed(self):
        self.dirty = True
        self.refresh_summary()

    def refresh(self, selection=None):
        for key, widget in self.fields.items():
            widget.setText(getattr(self.book, key))
        self.quality.blockSignals(True)
        self.quality.setCurrentIndex(QUALITIES.index(self.book.quality))
        self.quality.blockSignals(False)
        pixmap = QPixmap()
        if self.book.cover:
            pixmap.loadFromData(self.book.cover)
        if pixmap.isNull():
            self.cover.setText(tr("Cover"))
        else:
            self.cover.setPixmap(pixmap.scaled(
                204, 258, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            ))
        self.remove_cover_button.setEnabled(bool(self.book.cover))
        self.tree.blockSignals(True)
        self.tree.clear()
        for index, chapter in enumerate(self.book.chapters):
            item = QTreeWidgetItem(self.tree, [chapter.title, time_text(chapter.duration_ms)])
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            item.setData(0, ROLE, (index, -1))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            for position, track in enumerate(chapter.tracks):
                child = QTreeWidgetItem(item, [track.name, time_text(track.duration_ms)])
                child.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                child.setData(0, ROLE, (index, position))
            if selection and index == selection[0]:
                target = item if selection[1] == -1 else item.child(selection[1])
                if target:
                    if selection[1] != -1:
                        item.setExpanded(True)
                    self.tree.setCurrentItem(target)
        self.tree.blockSignals(False)
        self.update_actions()
        self.refresh_summary()

    def refresh_summary(self):
        name = self.path.name if self.path else tr("New Project")
        self.setWindowTitle(f"{name}{' *' if self.dirty else ''} · {APP_NAME} - {__version__}")
        tracks = self.book.tracks
        duration = time_text(sum(track.duration_ms for track in tracks))
        chapters = tr("Chapters · {count}", count=len(self.book.chapters))
        length = tr("Duration · {duration}", duration=duration)
        self.statusBar().showMessage(f"{chapters}   {length}")
        self.chapter_hint.setText(tr("Add or drop audio files.") if not tracks else
                                  tr("Double-click a chapter title to rename it."))
        title = self.book.title or tr("Untitled")
        author = self.book.author or tr("No Author")
        self.summary.setText(f"{title} · {author}\n{chapters}   {length}")
        valid = bool(tracks and self.book.title.strip() and self.book.author.strip())
        message = tr("Add audio files to calculate output settings.")
        if tracks:
            try:
                settings = audio_settings(self.book)
                channels = tr("mono") if settings.channels == 1 else tr("stereo")
                message = tr("AAC-LC · {bitrate:g} kbps (target) · {rate:g} kHz · {channels}",
                             bitrate=settings.bitrate / 1000, rate=settings.rate / 1000, channels=channels)
            except ValueError as error:
                message = str(error)
                valid = False
        self.parameters.setText(message)
        self.export_button.setEnabled(valid)
        self.export_button.setToolTip("" if valid else tr("Enter a title and author, and add compatible audio."))

    def choose_cover(self):
        path, _ = QFileDialog.getOpenFileName(
            self, tr("Choose Cover"), "", tr("Images (*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff)"),
        )
        if not path:
            return
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        size = reader.size()
        size.scale(1600, 1600, Qt.AspectRatioMode.KeepAspectRatio)
        if reader.size().width() > 1600 or reader.size().height() > 1600:
            reader.setScaledSize(size)
        image = reader.read()
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if image.isNull() or not image.convertToFormat(QImage.Format.Format_RGB888).save(buffer, "JPEG", 90):
            self.show_error(tr("Cover"), reader.errorString())
            return
        self.book.cover = bytes(data)
        self.changed()
        self.refresh()

    def remove_cover(self):
        self.book.cover = None
        self.changed()
        self.refresh()

    def choose_audio(self):
        audio_filter = f"{tr('Audio Files')} {AUDIO_EXTENSIONS};;{tr('All Files (*)')}"
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Add Audio Files"), "", audio_filter)
        self.add_audio([Path(path) for path in paths])

    def dragEnterEvent(self, event):
        if not self.job and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_audio(paths)
            event.acceptProposedAction()

    def add_audio(self, paths):
        if not paths or self.job:
            return
        workspace = Path(self.workspace.name)

        def complete(result):
            chapters, errors = result
            if chapters:
                self.book.chapters.extend(chapters)
                self.changed()
                self.refresh()
                self.navigate(1)
            if errors:
                self.show_error(tr("Some Files Could Not Be Added"), "\n\n".join(errors))

        self.start_job(tr("Importing Audio"), lambda notify, cancel: import_tracks(paths, workspace, notify, cancel), complete)

    def selected(self):
        return sorted(tuple(item.data(0, ROLE)) for item in self.tree.selectedItems())

    def mergeable(self, rows):
        return len(rows) > 1 and all(track == -1 for _, track in rows) and (
            rows[-1][0] - rows[0][0] + 1 == len(rows)
        )

    def update_actions(self):
        selected = self.selected()
        self.merge_button.setEnabled(self.mergeable(selected))
        self.remove_button.setEnabled(bool(selected))
        single = len(selected) == 1
        index, track = selected[0] if single else (0, -1)
        chapters = self.book.chapters
        self.split_button.setEnabled(single and track == -1 and len(chapters[index].tracks) > 1)
        position, count = (index, len(chapters)) if track == -1 else (track, len(chapters[index].tracks))
        self.up_button.setEnabled(single and position > 0)
        self.down_button.setEnabled(single and position + 1 < count)

    def merge(self):
        rows = self.selected()
        if self.mergeable(rows):
            first, last = rows[0][0], rows[-1][0]
            chapters = self.book.chapters
            chapters[first].tracks = [track for chapter in chapters[first:last + 1] for track in chapter.tracks]
            del chapters[first + 1:last + 1]
            self.changed()
            self.refresh((first, -1))

    def split(self):
        index, _ = self.selected()[0]
        chapter = self.book.chapters[index]
        self.book.chapters[index:index + 1] = [
            Chapter(chapter.title if position == 0 else Path(track.name).stem, [track])
            for position, track in enumerate(chapter.tracks)
        ]
        self.changed()
        self.refresh((index, -1))

    def move(self, offset):
        index, track = self.selected()[0]
        entries, position = (self.book.chapters, index) if track == -1 else (self.book.chapters[index].tracks, track)
        destination = position + offset
        entries[position], entries[destination] = entries[destination], entries[position]
        self.changed()
        self.refresh((destination, -1) if track == -1 else (index, destination))

    def remove_tracks(self):
        rows = self.selected()
        whole_chapters = {index for index, track in rows if track == -1}
        for index, track in reversed(rows):
            if track != -1 and index in whole_chapters:
                continue
            chapter = self.book.chapters[index]
            removed = chapter.tracks if track == -1 else [chapter.tracks.pop(track)]
            if track == -1 or not chapter.tracks:
                self.book.chapters.pop(index)
            for item in removed:
                item.path.unlink(missing_ok=True)
        self.changed()
        self.refresh()

    def rename_chapter(self, item, column):
        index, track = item.data(0, ROLE)
        chapter = self.book.chapters[index]
        if column != 0 or track != -1 or not item.text(0).strip():
            self.refresh((index, -1))
            return
        chapter.title = item.text(0).strip()
        self.changed()

    def confirm_discard(self):
        if not self.dirty:
            return True
        answer = QMessageBox.question(
            self, tr("Unsaved Project"), tr("Close the current project without saving?"),
            QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Discard

    def replace_project(self, book, path, workspace):
        self.workspace.cleanup()
        self.workspace = workspace
        self.book, self.path, self.dirty = book, path, False
        self.refresh()
        self.navigate(0)

    def new_project(self):
        if not self.job and self.confirm_discard():
            self.replace_project(Book(), None, TemporaryDirectory(prefix="yaab-project-"))

    def choose_project(self):
        if self.job or not self.confirm_discard():
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, tr("Open Project"), "", tr("YAAB Project (*.yaab)"),
        )
        if filename:
            self.load_project(Path(filename))

    def request_project(self, path):
        self.pending_project = path.resolve()
        self.open_pending_project()

    def open_pending_project(self):
        if self.job or self.confirming_project or self.pending_project is None:
            return
        path, self.pending_project = self.pending_project, None
        self.confirming_project = True
        try:
            if path != self.path and self.confirm_discard():
                self.load_project(path)
        finally:
            self.confirming_project = False
        if self.pending_project is not None and not self.job:
            QTimer.singleShot(0, self, self.open_pending_project)

    def register_file_association(self):
        target = appimage_path()
        if not target or self.job:
            return

        def task(notify, cancel):
            register_project_files(target)

        def complete(_):
            QMessageBox.information(
                self, tr("File Association"), tr("YAAB is available for opening .yaab project files."),
            )

        self.start_job(tr("Registering Project Files"), task, complete)

    def load_project(self, path):
        workspace = TemporaryDirectory(prefix="yaab-project-")

        def task(notify, cancel):
            try:
                return open_book(path, Path(workspace.name), notify, cancel)
            except BaseException:
                workspace.cleanup()
                raise

        self.start_job(tr("Opening Project"), task, lambda book: self.replace_project(book, path, workspace))

    def save_project(self):
        if not self.job:
            if self.path is None:
                self.save_as()
            else:
                self.save_to(self.path)

    def save_as(self):
        if self.job:
            return
        path = self.destination(tr("Save Project"), self.book.title or tr("Book"), ".yaab", tr("YAAB Project"))
        if path:
            self.save_to(path)

    def save_to(self, path):
        def complete(_):
            self.path, self.dirty = path, False
            self.refresh_summary()

        self.start_job(tr("Saving Project"), lambda notify, cancel: save_book(self.book, path, notify, cancel), complete)

    def destination(self, title, name, extension, description):
        name = "".join("_" if char in '/\\:*?"<>|' or ord(char) < 32 else char for char in name).strip(" .") or tr("Book")
        dialog = QFileDialog(self)
        dialog.setWindowTitle(title)
        dialog.setDirectory(str(Path.home()))
        dialog.setNameFilter(f"{description} (*{extension})")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix(extension[1:])
        dialog.selectFile(name + extension)
        if dialog.exec():
            path = Path(dialog.selectedFiles()[0])
            if path.suffix.lower() != extension:
                path = path.with_name(path.name + extension)
                if path.exists() and QMessageBox.question(self, title, tr("Replace {filename}?", filename=path.name)) != QMessageBox.StandardButton.Yes:
                    return None
            return path
        return None

    def choose_export(self):
        if self.job:
            return
        path = self.destination(tr("Create Audiobook"), self.book.title, ".m4b", tr("M4B Audiobook"))
        if path:
            self.start_job(
                tr("Creating Audiobook"), lambda notify, cancel: export_book(self.book, path, notify, cancel),
                lambda _: self.show_success(path),
            )

    def show_success(self, path):
        message = QMessageBox(QMessageBox.Icon.Information, tr("Audiobook Ready"), str(path), parent=self)
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.exec()

    def show_error(self, title, details):
        message = QMessageBox(QMessageBox.Icon.Warning, title, title, parent=self)
        message.setTextFormat(Qt.TextFormat.PlainText)
        message.setDetailedText(str(details))
        message.exec()

    def start_job(self, title, task, complete):
        job = Job(task, self)
        self.job = job
        self.dialog = JobDialog(title, job, self)

        def finished():
            self.dialog.accept()
            self.dialog.deleteLater()
            self.job = None
            if job.error is None:
                complete(job.result)
            elif not isinstance(job.error, Cancelled):
                self.show_error(title, str(job.error))
            job.deleteLater()
            self.open_pending_project()
            self.show_pending_update()

        job.finished.connect(finished)
        self.dialog.show()
        job.start()

    def closeEvent(self, event):
        if self.job or not self.confirm_discard():
            event.ignore()
        else:
            self.workspace.cleanup()
            event.accept()


def smoke_test(window):
    if window.windowIcon().isNull():
        raise RuntimeError("Missing application icon.")
    stable_version(__version__)
    window.apply_language("uk")
    window.build_ui()
    if window.pages.tabText(1) != "Розділи" or QCoreApplication.translate("QPlatformTheme", "Cancel") == "Cancel":
        raise RuntimeError("Missing Ukrainian application or dialog translations.")
    window.show()
    QApplication.processEvents()
    cancel = Event()

    def quiet(*args):
        pass

    with TemporaryDirectory(prefix="yaab-smoke-") as temporary:
        directory = Path(temporary)
        cover_path = directory / "cover.tiff"
        cover = QImage(16, 16, QImage.Format.Format_RGB888)
        cover.fill(Qt.GlobalColor.white)
        if not cover.save(str(cover_path), "TIFF") or QImageReader(str(cover_path)).read().isNull():
            raise RuntimeError("TIFF cover support is unavailable.")

        inputs = []
        for index, frames in enumerate((1700, 5100)):
            path = directory / f"{index + 1} Розділ.wav"
            with wave.open(str(path), "wb") as source:
                source.setparams((1, 2, 16000, frames, "NONE", "not compressed"))
                source.writeframes(bytes(frames * 2))
            inputs.append(path)
        chapters, errors = import_tracks(inputs, directory, quiet, cancel)
        if errors:
            raise RuntimeError(errors)
        book = Book(title="Книга", author="Автор", chapters=chapters)
        output = directory / "Книга.m4b"
        export_book(book, output, quiet, cancel)
        data = json.loads(run("ffprobe", [
            "-v", "error", "-show_chapters", "-show_format", "-of", "json", str(output),
        ], cancel))
        titles = [chapter["tags"]["title"] for chapter in data["chapters"]]
        if titles != [path.stem for path in inputs] or data["format"]["tags"].get("media_type") != "2":
            raise RuntimeError("Missing chapter titles or audiobook metadata.")
    window.close()


def main():
    app = Application(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setWindowIcon(QIcon(str(ICON)))
    window = Window()
    if "--self-test" in sys.argv:
        try:
            smoke_test(window)
        except Exception as error:
            if sys.stderr is not None:
                print(error, file=sys.stderr)
            return 1
        return 0
    app.window = window
    window.show()
    if app.starting_project is not None:
        window.request_project(app.starting_project)
    elif len(sys.argv) == 2 and Path(sys.argv[1]).suffix.lower() == ".yaab":
        window.request_project(Path(sys.argv[1]))
    QTimer.singleShot(700, window, window.check_updates)
    return app.exec()
