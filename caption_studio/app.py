"""SI Caption Studio - main window."""
from __future__ import annotations

import bisect
import os
import sys
import tempfile
import time
import traceback
from fractions import Fraction
from typing import List, Optional

from PySide6.QtCore import QPointF, QSettings, QSize, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QFont, QKeySequence, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QDoubleSpinBox, QFileDialog, QFormLayout, QFrame, QGraphicsScene, QGraphicsView, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox,
    QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from . import (__version__, appupdate, cea608, cea708, cli, dialogs, downloader, engine, formats, pipeline,
               project, splash, theme, timeline, translate)
from .cues import (CheckOptions, Cue, ReflowOptions, apply_rules, fix_timing, load_caption_file,
                   parse_rules, reflow, replace_text, set_speaker, shift)
from . import licensing
from .licensing import LIC, PRO_FEATURES, edition, is_pro
from .silicense_qt import LicenseDialog, enforce

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
    HAVE_MEDIA = True
except Exception:                                      # pragma: no cover
    HAVE_MEDIA = False

APP_NAME = "SI Caption Studio"
VERSION = __version__
MEDIA_FILTER = ("Media files (*.mp4 *.mov *.mkv *.m4v *.avi *.webm *.ts *.mts *.m2ts *.mxf *.wmv "
                "*.mp3 *.wav *.m4a *.aac *.flac *.ogg);;All files (*.*)")
CAPTION_FILTER = "Caption files (*.srt *.vtt *.json);;All files (*.*)"
MODES = [("Pop-on", "popon"), ("Roll-up, 2 rows", "rollup2"), ("Roll-up, 3 rows", "rollup3")]
LANGUAGES = [
    ("Auto-detect", "auto"), ("English", "en"), ("Spanish", "es"), ("French", "fr"),
    ("German", "de"), ("Italian", "it"), ("Portuguese", "pt"), ("Dutch", "nl"),
    ("Polish", "pl"), ("Swedish", "sv"), ("Russian", "ru"), ("Ukrainian", "uk"),
    ("Turkish", "tr"), ("Japanese", "ja"), ("Korean", "ko"), ("Chinese", "zh"),
    ("Arabic", "ar"), ("Hindi", "hi"),
]
ENCODERS = [
    ("Copy original (no re-encode)", "copy"),
    ("H.264 - Apple VideoToolbox", "h264_videotoolbox") if sys.platform == "darwin" else ("H.264 - NVIDIA NVENC", "h264_nvenc"),
    ("H.264 - x264 (CPU)", "libx264"),
    ("HEVC - Apple VideoToolbox", "hevc_videotoolbox") if sys.platform == "darwin" else ("HEVC - NVIDIA NVENC", "hevc_nvenc"),
    ("HEVC - x265 (CPU)", "libx265"),
]
CONTAINERS = [("MP4", "mp4"), ("QuickTime MOV", "mov"), ("Matroska MKV", "mkv"), ("MPEG-TS", "ts")]


# ---------------------------------------------------------------- helpers

def fmt_time(t: float) -> str:
    ms = max(0, int(round(t * 1000)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h}:{m:02d}:{s:02d}.{ms:03d}"


def parse_time(s: str) -> Optional[float]:
    s = s.strip().replace(",", ".")
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        return None
    if not parts or len(parts) > 3:
        return None
    t = 0.0
    for p in parts:
        t = t * 60 + p
    return max(0.0, t)


nominal_fps = pipeline.nominal_fps


class Task(QThread):
    """Runs engine work off the UI thread."""
    progress = Signal(str, object)
    live = Signal(object)
    finished_ok = Signal(object)
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self.fn = fn
        self.job = engine.Job()

    def run(self):
        try:
            result = self.fn(self.job, lambda s, f: self.progress.emit(s, f), self.live.emit)
            self.finished_ok.emit(result)
        except engine.Cancelled:
            self.cancelled.emit()
        except engine.EngineError as e:
            if self.job.cancelled:
                self.cancelled.emit()
            else:
                self.failed.emit(str(e))
        except Exception:                               # unexpected: show the trace
            if self.job.cancelled:
                self.cancelled.emit()
            else:
                self.failed.emit(traceback.format_exc(limit=6))


def card(title: str):
    frame = QFrame()
    frame.setObjectName("Card")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 10, 14, 12)
    lay.setSpacing(7)
    lab = QLabel(title.upper())
    lab.setObjectName("CardTitle")
    lay.addWidget(lab)
    return frame, lay


def muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Muted")
    lab.setWordWrap(True)
    return lab


def form() -> QFormLayout:
    f = QFormLayout()
    f.setContentsMargins(0, 0, 0, 0)
    f.setHorizontalSpacing(10)
    f.setVerticalSpacing(6)
    f.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    return f


# ---------------------------------------------------------------- preview

class Stage(QGraphicsView):
    """Video preview with the active caption drawn on top."""

    def __init__(self):
        super().__init__()
        self.setObjectName("Stage")
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.NoFrame)
        self.setBackgroundBrush(QColor("#000000"))
        self.setMinimumHeight(180)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.video_item = None
        if HAVE_MEDIA:
            self.video_item = QGraphicsVideoItem()
            self._scene.addItem(self.video_item)
        self.caption = QLabel(self)
        self.caption.setAlignment(Qt.AlignCenter)
        self.caption.hide()
        self.hint = QLabel("Open a video to begin", self)
        self.hint.setAlignment(Qt.AlignCenter)
        self.hint.setStyleSheet(f"color: {theme.MUTED}; font-size: 14px; background: transparent;")
        self.position = "bottom"
        self._text = ""

    def set_caption(self, text: str):
        if text == self._text:
            return
        self._text = text
        self.caption.setText(text)
        self.caption.setVisible(bool(text))
        self._layout()

    def set_position(self, position: str):
        self.position = position
        self._layout()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._layout()

    def _layout(self):
        w, h = self.viewport().width(), self.viewport().height()
        self._scene.setSceneRect(0, 0, w, h)
        if self.video_item is not None:
            self.video_item.setSize(self.viewport().size())
        self.hint.setGeometry(0, 0, w, h)
        px = max(11, int(h * 0.052))
        self.caption.setStyleSheet(
            f"background: rgba(0,0,0,205); color: white; padding: {px // 4}px {px // 2}px;"
            f"font-family: Consolas, 'Lucida Console', monospace; font-size: {px}px;")
        self.caption.adjustSize()
        cw, ch = self.caption.width(), self.caption.height()
        y = int(h * 0.06) if self.position == "top" else h - ch - int(h * 0.07)
        self.caption.move((w - cw) // 2, max(0, y))


# ---------------------------------------------------------------- settings

class SettingsDialog(QDialog):
    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Settings")
        self.setMinimumWidth(1000)
        self.task: Optional[Task] = None
        self.action_buttons: List[QPushButton] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 14)
        outer.setSpacing(12)
        cols = QHBoxLayout()
        cols.setSpacing(12)
        lay = QVBoxLayout()
        lay.setSpacing(12)
        right = QVBoxLayout()
        right.setSpacing(12)
        cols.addLayout(lay, 5)
        cols.addLayout(right, 6)
        outer.addLayout(cols)

        def action(text, slot, tip=""):
            b = QPushButton(text)
            b.setObjectName("Tool")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            self.action_buttons.append(b)
            return b

        # --- FFmpeg
        c, cl = card("FFmpeg")
        self.lbl_ffmpeg = QLabel()
        self.lbl_ffmpeg.setWordWrap(True)
        cl.addWidget(self.lbl_ffmpeg)
        row = QHBoxLayout()
        row.addWidget(action("Update to latest release", lambda: self.update_ffmpeg("release"),
                             "Download the newest stable FFmpeg (gyan.dev full build)"))
        row.addWidget(action("Get nightly build", lambda: self.update_ffmpeg("nightly"),
                             "Newest development build - may be less stable"))
        self.btn_rollback = action("Roll back", self.roll_back,
                                   "Return to the previous FFmpeg, or to the built-in one")
        row.addWidget(self.btn_rollback)
        row.addStretch()
        cl.addLayout(row)
        cl.addWidget(muted("A new build is only switched to after it passes a Whisper check. "
                           "The previous one is kept for Roll back."))
        self.ffmpeg = QLineEdit(win.ffmpeg_custom)
        self.ffmpeg.setPlaceholderText("Optional: use my own ffmpeg instead" if engine.IS_MAC
                                       else "Optional: use my own ffmpeg.exe instead")
        b = QPushButton("…")
        b.setObjectName("Tool")
        b.setFixedWidth(34)
        b.clicked.connect(lambda: self._browse(self.ffmpeg, "All files (*)" if engine.IS_MAC
                                                else "ffmpeg.exe (ffmpeg.exe)"))
        row = QHBoxLayout()
        row.addWidget(self.ffmpeg, 1)
        row.addWidget(b)
        cl.addLayout(row)
        lay.addWidget(c)

        # --- models
        c, cl = card("Whisper models")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        self.model_rows = {}
        for r, entry in enumerate(downloader.MODELS):
            name = QLabel(entry.label)
            name.setObjectName("FileName")
            size = "1 MB" if entry.vad else (f"{entry.size / 1073741824:.1f} GB" if entry.size >= 1 << 30
                                             else f"{entry.size >> 20} MB")
            note = muted(f"{entry.note}  ·  {size}")
            btn = action("Download", lambda _=False, e=entry: self.get_model(e))
            btn.setFixedWidth(110)
            grid.addWidget(name, r, 0)
            grid.addWidget(note, r, 1)
            grid.addWidget(btn, r, 2)
            self.model_rows[entry.key] = btn
        grid.setColumnStretch(1, 1)
        cl.addLayout(grid)
        self.vad = QLineEdit(win.settings.value("vad_model", ""))
        self.vad.setPlaceholderText("VAD model in use (optional)")
        self.vad.setToolTip("A Silero VAD model lets Whisper cut the audio at pauses instead of at\n"
                            "fixed intervals, which improves caption timing.")
        b = QPushButton("…")
        b.setObjectName("Tool")
        b.setFixedWidth(34)
        b.clicked.connect(lambda: self._browse(self.vad, "VAD model (*.bin)"))
        row = QHBoxLayout()
        row.addWidget(self.vad, 1)
        row.addWidget(b)
        cl.addLayout(row)
        cl.addWidget(muted(f"Downloads are saved in {downloader.data_dir()}"))
        right.addWidget(c)

        # --- the app itself
        c, cl = card("SI Caption Studio")
        self.release = win.new_release
        self.lbl_app = QLabel()
        self.lbl_app.setWordWrap(True)
        self.btn_app = action("Check for updates", self.app_update)
        row = QHBoxLayout()
        row.addWidget(self.lbl_app, 1)
        row.addWidget(self.btn_app)
        cl.addLayout(row)
        self.chk_auto = QCheckBox("Check for a new version when the app starts")
        self.chk_auto.setChecked(win.settings.value("auto_update_check", "true") != "false")
        cl.addWidget(self.chk_auto)
        right.addWidget(c)
        right.addStretch()

        c, cl = card("Burned-in caption style")
        f = form()
        st = win.burn_style
        self.font = QLineEdit(st.font)
        self.size = QSpinBox()
        self.size.setRange(20, 140)
        self.size.setValue(st.size)
        self.size.setSuffix(" px at 1080p")
        self.box = QCheckBox("Opaque black box behind the text")
        self.box.setChecked(st.box)
        self.bold = QCheckBox("Bold")
        self.bold.setChecked(st.bold)
        f.addRow("Font", self.font)
        f.addRow("Size", self.size)
        f.addRow("", self.box)
        f.addRow("", self.bold)
        cl.addLayout(f)
        lay.addWidget(c)
        lay.addStretch()

        foot = QHBoxLayout()
        self.lbl_task = QLabel("")
        self.lbl_task.setObjectName("Stat")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(220)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.btn_stop = QPushButton("Cancel download")
        self.btn_stop.setObjectName("Tool")
        self.btn_stop.clicked.connect(self.cancel_task)
        self.btn_stop.hide()
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        foot.addWidget(self.lbl_task, 1)
        foot.addWidget(self.bar)
        foot.addWidget(self.btn_stop)
        foot.addWidget(self.buttons)
        outer.addLayout(foot)
        self.refresh()

    def _browse(self, edit: QLineEdit, flt: str):
        path, _ = QFileDialog.getOpenFileName(self, "Choose file", os.path.dirname(edit.text()), flt)
        if path:
            edit.setText(os.path.normpath(path))

    # ---- state

    def refresh(self):
        caps = self.win.caps
        if caps.ok:
            path = os.path.normcase(caps.path)
            if path == os.path.normcase(downloader.ffmpeg_path()):
                where = "downloaded by the updater"
            elif path.startswith(os.path.normcase(engine.resource_dir())) and getattr(sys, "frozen", False):
                where = "built into the app"
            else:
                where = caps.path
            whisper = "" if caps.whisper else f"  ·  <span style='color:{theme.BAD}'>no Whisper filter</span>"
            self.lbl_ffmpeg.setText(f"In use: <b>FFmpeg {caps.version.split('-full')[0]}</b>{whisper}"
                                    f"<br><span style='color:{theme.MUTED}'>{where}</span>")
        else:
            self.lbl_ffmpeg.setText(f"<span style='color:{theme.BAD}'>No working FFmpeg found.</span> "
                                    "Use Update to download one.")
        kinds = {"installed": "installed copy", "portable": "portable copy", "source": "running from source",
                 "mac": "Mac app"}
        text = f"Version <b>{VERSION}</b><br><span style='color:{theme.MUTED}'>{kinds[appupdate.kind()]}</span>"
        if self.release and self.release.newer:
            text = (f"Version <b>{VERSION}</b>  ·  <span style='color:{theme.AMBER}'>version "
                    f"{self.release.version} is available</span>"
                    f"<br><span style='color:{theme.MUTED}'>{kinds[appupdate.kind()]}</span>")
            self.btn_app.setText(f"Install {self.release.version} and restart" if appupdate.can_self_update()
                                 else "Open download page")
            self.btn_app.setToolTip(self.release.notes[:600])
        else:
            self.btn_app.setText("Check for updates")
        self.lbl_app.setText(text)
        busy = bool(self.task and self.task.isRunning())
        for b in self.action_buttons:
            b.setEnabled(not busy)
        self.btn_rollback.setEnabled(not busy and downloader.can_roll_back())
        folders = self.win.model_folders()
        for entry in downloader.MODELS:
            btn = self.model_rows[entry.key]
            have = downloader.model_location(entry, folders)
            btn.setText("Installed ✓" if have else "Download")
            btn.setToolTip(have)
            btn.setEnabled(not busy and not have)
        self.buttons.setEnabled(not busy)

    def run(self, fn, on_done):
        self.task = Task(fn, self)
        self.task.progress.connect(self.on_progress)
        self.task.finished_ok.connect(lambda r: (self.finish(""), on_done(r)))
        self.task.failed.connect(self.on_failed)
        self.task.cancelled.connect(lambda: self.finish("Cancelled. A partial download resumes next time."))
        self.bar.setRange(0, 0)
        self.bar.show()
        self.btn_stop.setEnabled(True)
        self.btn_stop.show()
        self.task.start()
        self.refresh()

    def on_progress(self, status: str, frac):
        self.lbl_task.setText(status)
        if frac is None:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(frac * 1000))

    def finish(self, text: str):
        self.bar.hide()
        self.btn_stop.hide()
        self.lbl_task.setText(text)
        QTimer.singleShot(0, self.refresh)

    def on_failed(self, message: str):
        self.finish("")
        head, _, rest = message.partition("\n\n")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(APP_NAME)
        box.setText(head)
        if rest:
            box.setInformativeText(rest)
        box.exec()

    def cancel_task(self):
        if self.task and self.task.isRunning():
            self.btn_stop.setEnabled(False)
            self.lbl_task.setText("Cancelling…")
            self.task.job.cancel()

    def done(self, code):
        if self.task and self.task.isRunning():
            self.task.job.cancel()
            self.task.wait(5000)
        super().done(code)

    # ---- actions

    def update_ffmpeg(self, channel: str):
        if engine.IS_MAC:
            self.lbl_task.setText("On a Mac, FFmpeg (with Whisper) comes inside the app and updates with it. "
                                  "To use a different FFmpeg, enter its path below.")
            return
        current = downloader.installed_ffmpeg_tag()
        using_downloaded = os.path.normcase(self.win.caps.path or "") == os.path.normcase(downloader.ffmpeg_path())

        def work(job, progress, live):
            progress("Checking for FFmpeg builds", None)
            build = downloader.ffmpeg_builds().get(channel)
            if build is None:
                raise engine.EngineError("No build of that kind is available right now.")
            if build.tag == current and using_downloaded:
                return build, None
            return build, downloader.install_ffmpeg(job, build, progress)

        def finished(result):
            build, caps = result
            if caps is None:
                self.lbl_task.setText(f"FFmpeg {build.label} is already installed.")
                return
            self.ffmpeg.clear()                      # a custom path would hide the new build
            self.win.ffmpeg_custom = ""
            self.win.detect_tools()
            self.win.update_state()
            self.lbl_task.setText(f"FFmpeg {build.label} installed and in use.")
            self.refresh()

        self.run(work, finished)

    def roll_back(self):
        try:
            text = downloader.roll_back_ffmpeg()
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Could not roll back.\n\n{e}")
            return
        self.win.detect_tools()
        self.win.update_state()
        self.lbl_task.setText(text)
        self.refresh()

    def app_update(self):
        rel = self.release
        if not (rel and rel.newer):                       # step 1: look
            def work(job, progress, live):
                progress("Checking for a new version", None)
                return appupdate.latest_release()

            def finished(found):
                self.release = found
                self.win.set_new_release(found if found.newer else None)
                self.lbl_task.setText(f"Version {found.version} is available." if found.newer
                                      else "You have the latest version.")
                self.refresh()

            self.run(work, finished)
            return
        if not appupdate.can_self_update():
            QDesktopServices.openUrl(QUrl(rel.url or rel.page))
            return
        if self.win.unsaved_work():
            ask = QMessageBox.question(self, APP_NAME, "The app will close and restart to update.\n\n"
                                       "Captions that have not been exported will be lost. Continue?")
            if ask != QMessageBox.Yes:
                return

        def work(job, progress, live):                    # step 2: install
            return appupdate.download_update(job, rel, progress)

        def finished(ready):
            try:
                appupdate.apply_and_restart(ready)
            except engine.EngineError as e:
                self.on_failed(str(e))
                return
            self.win._save_options()
            QApplication.instance().quit()

        self.run(work, finished)

    def get_model(self, entry):
        def work(job, progress, live):
            return downloader.download_model(job, entry, progress)

        def finished(path):
            if entry.vad:
                self.vad.setText(path)
                self.win.settings.setValue("vad_model", path)
                self.lbl_task.setText("Silero VAD installed and switched on.")
            else:
                self.win.settings.setValue("model", path)
                self.win.detect_tools()
                self.win.update_state()
                self.lbl_task.setText(f"{entry.label} installed and selected.")
            self.refresh()

        self.run(work, finished)


# ---------------------------------------------------------------- main window

STARTUP_STEPS = 10      # items the start-up screen counts: 2 in main() and 8 in MainWindow


class MainWindow(QMainWindow):
    def __init__(self, progress=None):
        super().__init__()
        self._startup = progress or (lambda status: None)   # tells the start-up screen what is being done
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(theme.app_icon())
        self.resize(1480, 900)
        self.setAcceptDrops(True)

        self.settings = QSettings("StreamingIdiot", "SI Caption Studio")
        self.ffmpeg_custom = self.settings.value("ffmpeg_custom", "") or ""   # set by the user only
        self.ffmpeg_path = ""                                                 # the one actually in use
        self.caps = engine.Capabilities()
        self.media: Optional[engine.MediaInfo] = None
        self.raw_cues: List[Cue] = []       # as transcribed / imported
        self.cues: List[Cue] = []           # formatted, editable
        self.starts: List[float] = []
        self.task: Optional[Task] = None
        self.loading_editor = False
        self.new_release = None             # appupdate.Release when a newer version exists
        self.raw_words = False              # raw_cues holds one word per cue
        self.project_path = ""
        self.saved_state = None             # what was last saved or exported, to spot unsaved work
        self.peaks_task: Optional[Task] = None
        self.check_dialog = None
        self.update_task: Optional[Task] = None
        self.burn_style = formats.AssStyle(
            font=self.settings.value("burn_font", "Arial"),
            size=int(self.settings.value("burn_size", 54)),
            box=self.settings.value("burn_box", "false") == "true",
            bold=self.settings.value("burn_bold", "false") == "true",
        )

        root = QWidget()
        root.setObjectName("Root")
        root.setAttribute(Qt.WA_StyledBackground, True)
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._startup("Building the window")
        outer.addWidget(self._build_header())
        split = QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(self._build_left())
        split.addWidget(self._build_center())
        split.addWidget(self._build_right())
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([340, 800, 340])
        outer.addWidget(split, 1)
        outer.addWidget(self._build_footer())

        self._startup("Starting the video player")
        self._init_player()
        self._shortcuts()
        self._startup("Loading your settings")
        self._load_options()
        self.detect_tools()
        self._startup("Looking for translation models")
        model = translate.best_installed()
        self.btn_translate.setToolTip(
            "Translate the captions into another language on this computer (Pro)\n"
            + (f"Model installed: {model.label}" if model else "The model is downloaded the first time you use it"))
        self._startup("Preparing the caption editor")
        self.refresh_table()
        self.update_state()
        self.saved_state = self.state_key()
        self._startup = lambda status: None             # later re-checks are not part of start-up
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self.autosave)
        self.autosave_timer.start(20000)
        self.history = [self._snapshot()]   # undo steps: every state the captions have been in
        self.hist_i = 0
        self.hist_typing = None             # (caption, time) of the last text-only step
        self.history_timer = QTimer(self)
        self.history_timer.timeout.connect(self.record_history)
        self.history_timer.start(400)

    # ------------------------------------------------------------ building

    def _build_header(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("Header")
        bar.setFixedHeight(68)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 16, 0)
        lay.addWidget(theme.TitleWidget("Caption Studio", "v" + VERSION.rsplit(".", 1)[0]))
        lay.addStretch()
        self.chip_ffmpeg = QLabel("FFmpeg")
        self.chip_ffmpeg.setObjectName("Chip")
        self.chip_whisper = QLabel("Whisper")
        self.chip_whisper.setObjectName("Chip")
        for chip in (self.chip_ffmpeg, self.chip_whisper):
            chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            chip.setFixedHeight(24)
        lay.addWidget(self.chip_ffmpeg)
        lay.addWidget(self.chip_whisper)
        self.btn_project = QPushButton("Project")
        menu = QMenu(self.btn_project)
        menu.addAction("Open project…", self.open_project_dialog)
        self.act_save = menu.addAction("Save project", self.save_project)
        self.act_save_as = menu.addAction("Save project as…", lambda: self.save_project(ask=True))
        self.btn_project.setMenu(menu)
        self.btn_project.setToolTip("Save the captions and settings of this job to open again later (Ctrl+S)")
        lay.addWidget(self.btn_project)
        self.btn_batch = QPushButton("Batch…")
        self.btn_batch.setToolTip("Transcribe and export many files unattended")
        self.btn_batch.clicked.connect(self.open_batch)
        lay.addWidget(self.btn_batch)
        self.btn_update = QPushButton("Update available")
        self.btn_update.setObjectName("Primary")
        self.btn_update.clicked.connect(self.open_settings)
        self.btn_update.hide()
        lay.addWidget(self.btn_update)
        b = QPushButton("Settings")
        b.clicked.connect(self.open_settings)
        lay.addWidget(b)
        self.btn_register = QPushButton()
        self.btn_register.clicked.connect(self.open_register)
        lay.addWidget(self.btn_register)
        self.btn_register.setVisible(licensing.ENABLED)     # registration is off while testing
        if licensing.ENABLED:
            self.update_register_button()
        return bar

    # ------------------------------------------------------------ registration

    def update_register_button(self):
        st = LIC.status()
        if st.licensed:
            self.btn_register.setText("Registered · " + ("Pro" if st.tier >= 2 else "Standard"))
        elif st.state == "trial":
            self.btn_register.setText(f"Register ({st.days_left} day{'s' if st.days_left != 1 else ''} left)")
        else:
            self.btn_register.setText("Register…")
        self.btn_register.setToolTip(st.message + ("" if is_pro() else f"\nPro adds {PRO_FEATURES}."))

    def require_pro(self, what: str) -> bool:
        """True when Pro features may be used (Pro licence, or still in the trial)."""
        if is_pro():
            return True
        box = QMessageBox(QMessageBox.Information, APP_NAME,
                          f"{what} is part of the Pro edition.\n\nPro adds {PRO_FEATURES}.", parent=self)
        reg = box.addButton("Register…", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Close)
        box.exec()
        if box.clickedButton() is reg:
            self.open_register()
        return is_pro()

    def open_register(self):
        LicenseDialog(LIC, APP_NAME, self).exec()
        self.update_register_button()

    # ------------------------------------------------------------ app updates

    def set_new_release(self, rel):
        self.new_release = rel
        self.btn_update.setVisible(bool(rel))
        if rel:
            self.btn_update.setText(f"Update to {rel.version}")
            self.btn_update.setToolTip("A new version of SI Caption Studio is available")

    def check_for_update(self):
        """Quiet look for a newer release, shortly after the window opens."""
        appupdate.clean_up()
        if self.settings.value("auto_update_check", "true") == "false":
            return
        self.update_task = Task(lambda job, progress, live: appupdate.release_if_newer(), self)
        self.update_task.finished_ok.connect(self.set_new_release)
        self.update_task.start()

    def state_key(self):
        return (self.media.path if self.media else "",
                tuple((round(c.start, 3), round(c.end, 3), c.text, c.position, c.text2) for c in self.cues))

    def unsaved_work(self) -> bool:
        return bool(self.cues) and self.state_key() != self.saved_state

    def _side(self, widgets) -> QWidget:
        inner = QWidget()
        inner.setObjectName("Side")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(10)
        for w in widgets:
            lay.addWidget(w)
            for combo in w.findChildren(QComboBox):     # let long entries shrink with the panel
                combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                combo.setMinimumContentsLength(10)
        lay.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(320)
        scroll.setMaximumWidth(420)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setStyleSheet("QScrollArea { background: transparent; }")
        return scroll

    def _build_left(self) -> QWidget:
        # source
        c1, l1 = card("Source")
        self.btn_open = QPushButton("Open video or audio…\nor drop a file anywhere")
        self.btn_open.setObjectName("Drop")
        self.btn_open.clicked.connect(self.open_media_dialog)
        l1.addWidget(self.btn_open)
        self.lbl_file = QLabel("No file loaded")
        self.lbl_file.setObjectName("FileName")
        self.lbl_file.setWordWrap(True)
        self.lbl_info = muted("")
        l1.addWidget(self.lbl_file)
        l1.addWidget(self.lbl_info)
        self.btn_import = QPushButton("Import existing captions…")
        self.btn_import.setToolTip("Load an SRT or WebVTT file instead of transcribing")
        self.btn_import.clicked.connect(self.import_captions)
        l1.addWidget(self.btn_import)

        # transcription
        c2, l2 = card("Transcription")
        f = form()
        self.cmb_model = QComboBox()
        self.cmb_model.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_model.setMinimumContentsLength(12)
        bm = QPushButton("…")
        bm.setObjectName("Tool")
        bm.setFixedWidth(34)
        bm.setToolTip("Choose a Whisper model file (ggml-*.bin)")
        bm.clicked.connect(self.browse_model)
        row = QHBoxLayout()
        row.addWidget(self.cmb_model, 1)
        row.addWidget(bm)
        f.addRow("Model", row)
        self.cmb_lang = QComboBox()
        for name, code in LANGUAGES:
            self.cmb_lang.addItem(name, code)
        f.addRow("Language", self.cmb_lang)
        self.spn_queue = QSpinBox()
        self.spn_queue.setRange(3, 60)
        self.spn_queue.setSuffix(" s")
        self.spn_queue.setToolTip("How much audio Whisper hears at once. Longer gives better accuracy;\n"
                                  "shorter gives tighter timing.")
        f.addRow("Audio window", self.spn_queue)
        l2.addLayout(f)
        self.chk_gpu = QCheckBox("Use GPU acceleration")
        l2.addWidget(self.chk_gpu)
        self.chk_words = QCheckBox("Word-level timing")
        self.chk_words.setToolTip("Each caption starts when its first word is spoken, instead of sharing\n"
                                  "out a long passage's time by text length. Needs FFmpeg 9 or newer.")
        l2.addWidget(self.chk_words)
        self.chk_translate = QCheckBox("Translate to English")
        self.chk_translate.setToolTip("Whisper writes English captions for speech in another language.\n"
                                      "Transcribe once without and once with this to get both languages.")
        l2.addWidget(self.chk_translate)
        bw = QPushButton("Word list…")
        bw.setObjectName("Tool")
        bw.setToolTip("Names and terms to correct after every transcription")
        bw.clicked.connect(self.edit_word_list)
        self.btn_translate = QPushButton("Translate captions…")
        self.btn_translate.setObjectName("Tool")
        self.btn_translate.setToolTip("Translate the captions into another language on this computer (Pro)")
        self.btn_translate.clicked.connect(self.open_translate)
        l2.addWidget(bw)
        l2.addWidget(self.btn_translate)
        self.btn_transcribe = QPushButton("Transcribe")
        self.btn_transcribe.setObjectName("Primary")
        self.btn_transcribe.clicked.connect(self.start_transcribe)
        l2.addWidget(self.btn_transcribe)

        # formatting
        c3, l3 = card("Caption formatting")
        f = form()
        self.spn_chars = QSpinBox()
        self.spn_chars.setRange(16, 60)
        self.spn_chars.setToolTip("CEA-608 allows at most 32 characters per line")
        self.spn_lines = QSpinBox()
        self.spn_lines.setRange(1, 4)
        self.spn_min = QDoubleSpinBox()
        self.spn_min.setRange(0.3, 5.0)
        self.spn_min.setSingleStep(0.1)
        self.spn_min.setSuffix(" s")
        self.spn_max = QDoubleSpinBox()
        self.spn_max.setRange(2.0, 20.0)
        self.spn_max.setSingleStep(0.5)
        self.spn_max.setSuffix(" s")
        self.cmb_pos = QComboBox()
        self.cmb_pos.addItem("Bottom", "bottom")
        self.cmb_pos.addItem("Top", "top")
        self.cmb_pos.currentIndexChanged.connect(lambda: self.stage.set_position(self.cmb_pos.currentData()))
        f.addRow("Characters per line", self.spn_chars)
        f.addRow("Lines per caption", self.spn_lines)
        f.addRow("Shortest caption", self.spn_min)
        f.addRow("Longest caption", self.spn_max)
        f.addRow("Position", self.cmb_pos)
        self.cmb_mode = QComboBox()
        for name, key in MODES:
            self.cmb_mode.addItem(name, key)
        self.cmb_mode.setToolTip("How CEA-608/708 captions appear (SCC, MCC and embedded captions).\n"
                                 "Pop-on: whole captions appear at once - films and edited video.\n"
                                 "Roll-up: lines scroll up as they arrive - news and live-style content.")
        f.addRow("608/708 style", self.cmb_mode)
        l3.addLayout(f)
        self.chk_upper = QCheckBox("ALL CAPS")
        self.chk_music = QCheckBox("Remove music-only captions (♪)")
        l3.addWidget(self.chk_upper)
        l3.addWidget(self.chk_music)
        self.btn_reflow = QPushButton("Re-apply formatting")
        self.btn_reflow.setToolTip("Rebuild the captions from the original transcript with these settings.\n"
                                   "Manual edits are replaced.")
        self.btn_reflow.clicked.connect(self.apply_formatting)
        l3.addWidget(self.btn_reflow)
        return self._side([c1, c2, c3])

    def _build_center(self) -> QWidget:
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)

        top = QFrame()
        top.setObjectName("Screen")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(8, 8, 8, 2)
        tl.setSpacing(0)
        self.stage = Stage()
        tl.addWidget(self.stage, 1)
        bar = QFrame()
        bar.setObjectName("EditorBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(12, 8, 12, 8)
        self.btn_play = QPushButton("▶")
        self.btn_play.setObjectName("Play")
        self.btn_play.clicked.connect(self.toggle_play)
        self.lbl_time = QLabel("0:00:00.000")
        self.lbl_time.setStyleSheet("font-family: Consolas; font-size: 12px;")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.sliderMoved.connect(self.seek_ms)
        self.lbl_dur = QLabel("0:00:00")
        self.lbl_dur.setObjectName("Muted")
        bl.addWidget(self.btn_play)
        bl.addWidget(self.lbl_time)
        bl.addWidget(self.slider, 1)
        bl.addWidget(self.lbl_dur)
        tl.addWidget(bar)
        self.timeline = timeline.Timeline()
        self.timeline.setToolTip("Click to move the playhead. Drag a caption to move it, or its edge to "
                                 "retime it.\nScroll to move through time, Ctrl+scroll to zoom.")
        self.timeline.seek.connect(lambda t: self.seek_ms(int(t * 1000)))
        self.timeline.cueSelected.connect(self.timeline_selected)
        self.timeline.cueChanged.connect(self.timeline_changed)
        tl.addWidget(self.timeline)
        split.addWidget(top)

        bottom = QFrame()
        bottom.setObjectName("Screen")
        bo = QVBoxLayout(bottom)
        bo.setContentsMargins(4, 4, 4, 4)
        bo.setSpacing(0)
        tools = QFrame()
        tools.setObjectName("ToolBar")
        tb = QHBoxLayout(tools)
        tb.setContentsMargins(12, 6, 12, 6)
        tb.setSpacing(6)

        def tool(text, tip, slot):
            b = QPushButton(text)
            b.setObjectName("Tool")
            b.setToolTip(tip)
            b.clicked.connect(slot)
            tb.addWidget(b)
            return b

        self.btn_undo = tool("↶", "Undo the last change to the captions (Ctrl+Z)", self.undo)
        self.btn_redo = tool("↷", "Redo (Ctrl+Y)", self.redo)
        self.btn_undo.setEnabled(False)
        self.btn_redo.setEnabled(False)
        self.tool_buttons = [
            tool("＋ Add", "Add a caption at the playhead", self.add_cue),
            tool("Delete", "Delete the selected captions (Del)", self.delete_cues),
            tool("Split", "Split the caption at the text cursor", self.split_cue),
            tool("Merge", "Merge the caption with the next one", self.merge_cue),
            tool("Shift…", "Move all captions earlier or later", self.shift_all),
            tool("Speaker", "Mark the selected captions as a change of speaker", lambda: None),
            tool("Replace…", "Find and replace text in all captions (Ctrl+H)", self.find_replace),
            tool("Check…", "List captions that break delivery rules (reading rate, length, overlaps)",
                 self.open_check),
        ]
        self.btn_speaker = self.tool_buttons[5]
        self.btn_speaker.clicked.disconnect()
        sm = QMenu(self.btn_speaker)
        sm.addAction("New speaker  >>\tCtrl+G", lambda: self.mark_speaker(""))
        sm.addAction("Speaker name…\tCtrl+Shift+G", self.name_speaker)
        sm.addSeparator()
        sm.addAction("Remove the mark", lambda: self.mark_speaker(None))
        self.btn_speaker.setMenu(sm)
        tb.addStretch()
        self.lbl_stats = QLabel("")
        self.lbl_stats.setObjectName("Stat")
        tb.addWidget(self.lbl_stats)
        bo.addWidget(tools)

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["#", "START", "END", "LENGTH", "CPS", "CAPTION", "SECOND LANGUAGE"])
        self.table.setColumnHidden(6, True)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(True)
        hh = self.table.horizontalHeader()
        hh.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col, w in enumerate((48, 104, 104, 70, 54)):
            hh.setSectionResizeMode(col, QHeaderView.Fixed)
            self.table.setColumnWidth(col, w)
        hh.setSectionResizeMode(5, QHeaderView.Stretch)
        hh.setSectionResizeMode(6, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.on_select)
        self.table.cellDoubleClicked.connect(lambda r, c: self.seek_to_row(r, play=True))
        bo.addWidget(self.table, 1)

        ed = QFrame()
        ed.setObjectName("EditorBar")
        el = QGridLayout(ed)
        el.setContentsMargins(12, 10, 12, 10)
        el.setHorizontalSpacing(8)
        el.setVerticalSpacing(6)
        self.ed_start = QLineEdit()
        self.ed_end = QLineEdit()
        for e in (self.ed_start, self.ed_end):
            e.setFixedWidth(118)
            e.setStyleSheet("font-family: Consolas;")
            e.editingFinished.connect(self.editor_times_changed)
        b1 = QPushButton("⇤ playhead")
        b1.setObjectName("Tool")
        b1.setToolTip("Set the start to the current playback position")
        b1.clicked.connect(lambda: self.set_edge_to_playhead(True))
        b2 = QPushButton("⇤ playhead")
        b2.setObjectName("Tool")
        b2.setToolTip("Set the end to the current playback position")
        b2.clicked.connect(lambda: self.set_edge_to_playhead(False))
        self.ed_text = QPlainTextEdit()
        self.ed_text.setFixedHeight(112)
        self.ed_text.setStyleSheet("font-family: Consolas; font-size: 14px;")
        self.ed_text.setPlaceholderText("Select a caption to edit it")
        self.ed_text.textChanged.connect(self.editor_text_changed)
        self.ed_text2 = QPlainTextEdit()
        self.ed_text2.setFixedHeight(112)
        self.ed_text2.setStyleSheet(f"font-family: Consolas; font-size: 14px; color: {theme.CYAN};")
        self.ed_text2.textChanged.connect(self.editor_text2_changed)
        self.ed_text2.hide()
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("Stat")
        el.addWidget(muted("Start"), 0, 0)
        el.addWidget(self.ed_start, 0, 1)
        el.addWidget(b1, 0, 2)
        el.addWidget(muted("End"), 1, 0)
        el.addWidget(self.ed_end, 1, 1)
        el.addWidget(b2, 1, 2)
        self.cmb_cue_pos = QComboBox()
        for name, key in (("Default position", ""), ("Top", "top"), ("Bottom", "bottom")):
            self.cmb_cue_pos.addItem(name, key)
        self.cmb_cue_pos.setToolTip("Where this caption sits, e.g. Top to keep it off a lower-third graphic")
        self.cmb_cue_pos.currentIndexChanged.connect(self.editor_position_changed)
        el.addWidget(self.lbl_count, 3, 0, 1, 3)
        el.addWidget(self.cmb_cue_pos, 2, 0, 1, 3)
        el.addWidget(self.ed_text, 0, 3, 4, 1)
        el.addWidget(self.ed_text2, 0, 4, 4, 1)
        el.setColumnStretch(3, 1)
        el.setColumnStretch(4, 1)
        self.editor = ed
        bo.addWidget(ed)
        split.addWidget(bottom)
        split.setSizes([430, 420])
        self.table.viewport().setAutoFillBackground(False)
        wrap = QWidget()
        wl = QVBoxLayout(wrap)
        wl.setContentsMargins(2, 10, 2, 10)
        wl.addWidget(split)
        return wrap

    def _build_right(self) -> QWidget:
        c1, l1 = card("Caption files")
        l1.addWidget(muted("Sidecar files written next to the output video."))
        self.fmt_checks = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        for i, fmt in enumerate(formats.FORMATS.values()):
            chk = QCheckBox(f"{fmt.label}  ({fmt.ext})")
            chk.setToolTip(fmt.note)
            self.fmt_checks[fmt.key] = chk
            grid.addWidget(chk, i, 0)
        l1.addLayout(grid)

        c2, l2 = card("Captioned video")
        self.chk_sei = QCheckBox("Embed CEA-608 closed captions")
        self.chk_sei.setToolTip("Writes line-21 captions into the video stream itself (ATSC A/53 SEI).\n"
                                "TVs, broadcast systems and players show them from the CC button.")
        self.chk_708 = QCheckBox("Include CEA-708 (DTVCC service 1)")
        self.chk_708.setToolTip("Adds the digital 708 caption service alongside the 608 data")
        self.chk_soft = QCheckBox("Add a selectable subtitle track")
        self.chk_soft.setToolTip("A text track players can switch on (MP4, MOV and MKV)")
        self.chk_burn = QCheckBox("Burn captions into the picture")
        self.chk_burn.setToolTip("Open captions that are always visible. Re-encodes the video.")
        row708 = QHBoxLayout()
        row708.setContentsMargins(22, 0, 0, 0)
        row708.addWidget(self.chk_708)
        l2.addWidget(self.chk_sei)
        l2.addLayout(row708)
        l2.addWidget(self.chk_soft)
        l2.addWidget(self.chk_burn)
        f = form()
        self.cmb_second = QComboBox()
        self.cmb_second.addItem("None", "")
        for lname, code in translate.LANGUAGES:
            self.cmb_second.addItem(lname + ("" if cea608.can_carry(code) else "  (no CC3)"), code)
        self.cmb_second.setToolTip(
            "A second language beside the first, translated on this computer:\n"
            "•  CC3 beside CC1 in the embedded CEA-608 captions\n"
            "•  service 2 beside service 1 in CEA-708\n"
            "•  a second selectable subtitle track\n"
            "•  extra caption files such as name.es.srt; the MCC file carries both languages,\n"
            "    and name.en-es.scc carries both as CC1 and CC2\n"
            "Languages marked (no CC3) use a script CEA-608 cannot show; they get everything except CC3.\n"
            "Each caption's translation appears in the table, where you can correct it.")
        self.btn_second = QPushButton("Translate now")
        self.btn_second.setObjectName("Tool")
        self.btn_second.setToolTip("Translate the captions into the second language now, so you can check "
                                   "and correct them before exporting")
        self.btn_second.clicked.connect(self.translate_second_now)
        self.cmb_burn = QComboBox()
        for bname, key in (("First language", "first"), ("Second language", "second"), ("Both languages", "both")):
            self.cmb_burn.addItem(bname, key)
        self.cmb_burn.setToolTip("Which language is burned into the picture")
        f.addRow("2nd language", self.cmb_second)
        f.addRow("", self.btn_second)
        f.addRow("Burn in", self.cmb_burn)
        self.second_shown = ""
        self.cmb_second.currentIndexChanged.connect(self.second_changed)
        self.cmb_container = QComboBox()
        for name, key in CONTAINERS:
            self.cmb_container.addItem(name, key)
        self.cmb_encoder = QComboBox()
        self.spn_quality = QSpinBox()
        self.spn_quality.setRange(10, 40)
        self.spn_quality.setToolTip("Constant quality (CQ / CRF). Lower is better quality and a larger file.")
        f.addRow("Container", self.cmb_container)
        f.addRow("Video", self.cmb_encoder)
        f.addRow("Quality", self.spn_quality)
        l2.addLayout(f)
        self.lbl_video_note = muted("")
        l2.addWidget(self.lbl_video_note)
        for w in (self.chk_sei, self.chk_soft, self.chk_burn):
            w.toggled.connect(self.update_state)
        self.cmb_encoder.currentIndexChanged.connect(self.update_state)
        self.cmb_container.currentIndexChanged.connect(self.update_state)

        c3, l3 = card("Output")
        self.ed_outdir = QLineEdit()
        self.ed_outdir.setPlaceholderText("Same folder as the source")
        bo = QPushButton("…")
        bo.setObjectName("Tool")
        bo.setFixedWidth(34)
        bo.clicked.connect(self.browse_outdir)
        row = QHBoxLayout()
        row.addWidget(self.ed_outdir, 1)
        row.addWidget(bo)
        l3.addLayout(row)
        self.ed_name = QLineEdit()
        self.ed_name.setPlaceholderText("File name (without extension)")
        l3.addWidget(self.ed_name)
        self.btn_export = QPushButton("Export")
        self.btn_export.setObjectName("Primary")
        self.btn_export.clicked.connect(self.start_export)
        l3.addWidget(self.btn_export)
        return self._side([c1, c2, c3])

    def _build_footer(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("Footer")
        bar.setFixedHeight(40)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 14, 0)
        self.lbl_status = QLabel("Ready")
        self.lbl_status.setObjectName("Stat")
        self.progress = QProgressBar()
        self.progress.setFixedWidth(260)
        self.progress.setTextVisible(False)
        self.progress.hide()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("Tool")
        self.btn_cancel.clicked.connect(self.cancel_task)
        self.btn_cancel.hide()
        lay.addWidget(self.lbl_status, 1)
        lay.addWidget(self.progress)
        lay.addWidget(self.btn_cancel)
        v = QLabel(f"v{VERSION}")
        v.setObjectName("Muted")
        lay.addWidget(v)
        return bar

    def _shortcuts(self):
        QShortcut(QKeySequence("Ctrl+O"), self, self.open_media_dialog)
        QShortcut(QKeySequence("Ctrl+E"), self, self.start_export)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save_project)
        QShortcut(QKeySequence("Ctrl+H"), self, self.find_replace)
        QShortcut(QKeySequence("Ctrl+Z"), self, self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+Shift+Z"), self, self.redo)
        QShortcut(QKeySequence("Ctrl+G"), self, lambda: self.mark_speaker(""))
        QShortcut(QKeySequence("Ctrl+Shift+G"), self, self.name_speaker)
        QShortcut(QKeySequence("Ctrl+Space"), self, self.toggle_play)
        d = QShortcut(QKeySequence(Qt.Key_Delete), self.table, self.delete_cues)
        d.setContext(Qt.WidgetShortcut)
        s = QShortcut(QKeySequence(Qt.Key_Space), self.table, self.toggle_play)
        s.setContext(Qt.WidgetShortcut)

    # ------------------------------------------------------------ options

    def _load_options(self):
        s = self.settings
        self.spn_queue.setValue(int(s.value("queue", 20)))
        self.chk_gpu.setChecked(s.value("gpu", "true") == "true")
        self.chk_words.setChecked(s.value("word_timing", "true") == "true")
        self.cmb_mode.setCurrentIndex(max(0, self.cmb_mode.findData(s.value("mode", "popon"))))
        i = self.cmb_lang.findData(s.value("language", "en"))
        self.cmb_lang.setCurrentIndex(max(0, i))
        self.spn_chars.setValue(int(s.value("max_chars", 32)))
        self.spn_lines.setValue(int(s.value("max_lines", 2)))
        self.spn_min.setValue(float(s.value("min_dur", 1.0)))
        self.spn_max.setValue(float(s.value("max_dur", 7.0)))
        self.chk_upper.setChecked(s.value("upper", "false") == "true")
        self.chk_music.setChecked(s.value("strip_music", "false") == "true")
        self.cmb_pos.setCurrentIndex(max(0, self.cmb_pos.findData(s.value("position", "bottom"))))
        picked = s.value("formats", "srt,scc")
        for key, chk in self.fmt_checks.items():
            chk.setChecked(key in picked.split(","))
        self.chk_sei.setChecked(s.value("sei", "true") == "true")
        self.chk_708.setChecked(s.value("cea708", "true") == "true")
        self.chk_soft.setChecked(s.value("soft", "false") == "true")
        self.chk_burn.setChecked(s.value("burn", "false") == "true")
        self.set_second(s.value("second_lang", "es" if s.value("second_es", "false") == "true" else ""))
        self.cmb_burn.setCurrentIndex(max(0, self.cmb_burn.findData(s.value("burn_lang", "first"))))
        self.cmb_container.setCurrentIndex(max(0, self.cmb_container.findData(s.value("container", "mp4"))))
        self.spn_quality.setValue(int(s.value("quality", 20)))
        self.ed_outdir.setText(s.value("outdir", ""))

    def _save_options(self):
        s = self.settings
        b = lambda v: "true" if v else "false"
        s.setValue("ffmpeg_custom", self.ffmpeg_custom)
        s.setValue("model", self.cmb_model.currentData() or "")
        s.setValue("queue", self.spn_queue.value())
        s.setValue("gpu", b(self.chk_gpu.isChecked()))
        s.setValue("word_timing", b(self.chk_words.isChecked()))
        s.setValue("mode", self.cmb_mode.currentData())
        s.setValue("language", self.cmb_lang.currentData())
        s.setValue("max_chars", self.spn_chars.value())
        s.setValue("max_lines", self.spn_lines.value())
        s.setValue("min_dur", self.spn_min.value())
        s.setValue("max_dur", self.spn_max.value())
        s.setValue("upper", b(self.chk_upper.isChecked()))
        s.setValue("strip_music", b(self.chk_music.isChecked()))
        s.setValue("position", self.cmb_pos.currentData())
        s.setValue("formats", ",".join(k for k, c in self.fmt_checks.items() if c.isChecked()))
        s.setValue("sei", b(self.chk_sei.isChecked()))
        s.setValue("cea708", b(self.chk_708.isChecked()))
        s.setValue("soft", b(self.chk_soft.isChecked()))
        s.setValue("burn", b(self.chk_burn.isChecked()))
        s.setValue("second_lang", self.cmb_second.currentData() or "")
        s.setValue("burn_lang", self.cmb_burn.currentData())
        s.setValue("container", self.cmb_container.currentData())
        s.setValue("encoder", self.cmb_encoder.currentData() or "copy")
        s.setValue("quality", self.spn_quality.value())
        s.setValue("outdir", self.ed_outdir.text().strip())
        s.setValue("burn_font", self.burn_style.font)
        s.setValue("burn_size", self.burn_style.size)
        s.setValue("burn_box", b(self.burn_style.box))
        s.setValue("burn_bold", b(self.burn_style.bold))

    def closeEvent(self, e):
        if self.unsaved_work() and not getattr(self, "skip_save_prompt", False):
            ask = QMessageBox.question(
                self, APP_NAME, "Save these captions as a project before closing?",
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if ask == QMessageBox.Cancel or (ask == QMessageBox.Save and not self.save_project()):
                e.ignore()
                return
        for t in (self.task, self.peaks_task):
            if t and t.isRunning():
                t.job.cancel()
                t.wait(3000)
        self.autosave_timer.stop()
        project.clear_autosave()
        self._save_options()
        super().closeEvent(e)

    # ------------------------------------------------------------ tools

    def model_folders(self) -> List[str]:
        folders = [downloader.models_dir(), engine.app_dir(), os.path.join(engine.app_dir(), "models")]
        if self.ffmpeg_path:
            folders.append(os.path.dirname(self.ffmpeg_path))
        if not engine.IS_MAC:
            folders.append(r"F:\FFMPEG Tools")
        return folders

    def detect_tools(self):
        self._startup("Checking FFmpeg and Whisper")
        cands = engine.find_ffmpeg([self.ffmpeg_custom] if self.ffmpeg_custom else [])
        self.caps = engine.Capabilities()
        fallback = None
        for path in cands:
            caps = engine.capabilities(path)
            if caps.ok and caps.whisper:
                self.caps = caps
                break
            if caps.ok and fallback is None:
                fallback = caps
        else:
            if fallback:
                self.caps = fallback
        if self.caps.ok:
            self.ffmpeg_path = self.caps.path
            self.chip_ffmpeg.setText(f"FFmpeg {self.caps.version.split('-git')[0][:16]}")
            self.chip_ffmpeg.setProperty("state", "ok")
            self.chip_ffmpeg.setToolTip(self.caps.path)
        else:
            self.chip_ffmpeg.setText("FFmpeg not found")
            self.chip_ffmpeg.setProperty("state", "bad")
        self.chip_whisper.setText("Whisper ready" if self.caps.whisper else "No Whisper filter")
        self.chip_whisper.setProperty("state", "ok" if self.caps.whisper else "bad")
        for chip in (self.chip_ffmpeg, self.chip_whisper):
            chip.style().unpolish(chip)
            chip.style().polish(chip)

        # models: next to ffmpeg, next to the app, plus the remembered one
        self._startup("Looking for Whisper models")
        saved = self.settings.value("model", "") or ""
        models = engine.find_models(self.model_folders())
        if saved and os.path.isfile(saved) and saved not in models:
            models.insert(0, saved)
        self.cmb_model.clear()
        for m in models:
            if "silero" in os.path.basename(m).lower():
                continue
            self.cmb_model.addItem(os.path.basename(m)[5:-4], m)
            self.cmb_model.setItemData(self.cmb_model.count() - 1, m, Qt.ToolTipRole)
        i = self.cmb_model.findData(saved)
        if i >= 0:
            self.cmb_model.setCurrentIndex(i)

        # encoders
        self._startup("Checking video encoders")
        want = self.settings.value("encoder", "copy")
        self.cmb_encoder.blockSignals(True)
        self.cmb_encoder.clear()
        for name, key in ENCODERS:
            if key == "copy" or key in self.caps.encoders:
                self.cmb_encoder.addItem(name, key)
        self.cmb_encoder.setCurrentIndex(max(0, self.cmb_encoder.findData(want)))
        self.cmb_encoder.blockSignals(False)

    def open_settings(self):
        if self.busy():
            return
        self.settings.setValue("model", self.cmb_model.currentData() or "")
        dlg = SettingsDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return                       # downloads made in the dialog have already taken effect
        self.ffmpeg_custom = dlg.ffmpeg.text().strip()
        self.settings.setValue("auto_update_check", "true" if dlg.chk_auto.isChecked() else "false")
        self.settings.setValue("vad_model", dlg.vad.text().strip())
        self.burn_style.font = dlg.font.text().strip() or "Arial"
        self.burn_style.size = dlg.size.value()
        self.burn_style.box = dlg.box.isChecked()
        self.burn_style.bold = dlg.bold.isChecked()
        self._save_options()
        self.detect_tools()
        self.update_state()

    def browse_model(self):
        start = os.path.dirname(self.cmb_model.currentData() or self.ffmpeg_path or "")
        path, _ = QFileDialog.getOpenFileName(self, "Choose a Whisper model", start,
                                              "Whisper models (ggml-*.bin *.bin)")
        if not path:
            return
        path = os.path.normpath(path)
        i = self.cmb_model.findData(path)
        if i < 0:
            name = os.path.basename(path)
            self.cmb_model.addItem(name[5:-4] if name.lower().startswith("ggml-") else name, path)
            i = self.cmb_model.count() - 1
        self.cmb_model.setCurrentIndex(i)
        self.update_state()

    # ------------------------------------------------------------ player

    def _init_player(self):
        self.player = None
        if not HAVE_MEDIA:
            return
        try:
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.player.setAudioOutput(self.audio)
            self.player.setVideoOutput(self.stage.video_item)
            self.player.positionChanged.connect(self.on_position)
            self.player.durationChanged.connect(lambda d: self.slider.setRange(0, int(d)))
            self.player.playbackStateChanged.connect(
                lambda st: self.btn_play.setText("❚❚" if st == QMediaPlayer.PlayingState else "▶"))
        except Exception:
            self.player = None

    def position(self) -> float:
        return self.player.position() / 1000.0 if self.player else 0.0

    def toggle_play(self):
        if not self.player or not self.media:
            return
        if self.player.playbackState() == QMediaPlayer.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def seek_ms(self, ms: int):
        if self.player:
            self.player.setPosition(int(ms))
        else:
            self.on_position(int(ms))

    def seek_to_row(self, row: int, play: bool = False):
        if 0 <= row < len(self.cues):
            self.seek_ms(int(self.cues[row].start * 1000) + 1)
            if play and self.player:
                self.player.play()

    def on_position(self, ms: int):
        if not self.slider.isSliderDown():
            self.slider.setValue(int(ms))
        t = ms / 1000.0
        self.lbl_time.setText(fmt_time(t))
        i = bisect.bisect_right(self.starts, t) - 1
        text = ""
        if 0 <= i < len(self.cues) and self.cues[i].start <= t < self.cues[i].end:
            text = self.cues[i].text
            want = self.cues[i].position or self.cmb_pos.currentData()
            if want != self.stage.position:
                self.stage.set_position(want)
        self.stage.set_caption(text)
        self.timeline.set_position(t, bool(self.player and
                                           self.player.playbackState() == QMediaPlayer.PlayingState))

    # ------------------------------------------------------------ media

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            path = url.toLocalFile()
            if not path:
                continue
            if path.lower().endswith(project.EXT):
                self.open_project(path)
            elif os.path.splitext(path)[1].lower() in (".srt", ".vtt", ".json"):
                self.load_captions(path)
            else:
                self.open_media(path)
            break

    def open_media_dialog(self):
        if self.busy():
            return
        start = self.settings.value("last_dir", "")
        path, _ = QFileDialog.getOpenFileName(self, "Open video or audio", start,
                                              MEDIA_FILTER + ";;" + project.FILTER)
        if path and path.lower().endswith(project.EXT):
            self.open_project(os.path.normpath(path))
        elif path:
            self.open_media(os.path.normpath(path))

    def open_media(self, path: str, keep_captions: bool = False):
        if self.busy():
            return False
        if not keep_captions and not self.confirm_discard():
            return False
        if not self.caps.ok:
            QMessageBox.warning(self, APP_NAME, "FFmpeg was not found. Set its location in Settings first.")
            return
        info = engine.probe(self.ffmpeg_path, path)
        if not info.vcodec and not info.acodec:
            QMessageBox.warning(self, APP_NAME, "That file could not be read as video or audio.")
            return
        self.media = info
        self.settings.setValue("last_dir", os.path.dirname(path))
        self.lbl_file.setText(os.path.basename(path))
        self.lbl_file.setToolTip(path)
        self.lbl_info.setText(info.summary() + ("\nAlready contains closed captions" if info.has_cc else ""))
        self.ed_name.setText(os.path.splitext(os.path.basename(path))[0])
        self.lbl_dur.setText(fmt_time(info.duration)[:-4])
        self.slider.setRange(0, int(info.duration * 1000))
        self.stage.hint.setVisible(not info.has_video)
        self.stage.hint.setText("Audio only")
        if not keep_captions:
            self.raw_cues, self.cues = [], []
            self.raw_words = False
            self.project_path = ""
            self.saved_state = None
        self.timeline.set_media(info.duration)
        self.refresh_table()
        if not keep_captions:
            self.reset_history()
        if self.player:
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.pause()
        self.set_status(f"Loaded {os.path.basename(path)}")
        self.update_state()
        self.load_waveform()
        return True

    def load_waveform(self):
        """Read the audio peaks for the timeline in the background."""
        if self.peaks_task and self.peaks_task.isRunning():
            self.peaks_task.job.cancel()
            self.peaks_task.wait(3000)
        if not (self.media and self.media.acodec):
            return
        path, ffmpeg = self.media.path, self.ffmpeg_path
        self.timeline.set_loading(True)
        self.peaks_task = Task(lambda job, progress, live: (path, timeline.load_peaks(job, ffmpeg, path)), self)

        def ready(result):
            if self.media and result[0] == self.media.path:
                self.timeline.set_peaks(result[1])

        self.peaks_task.finished_ok.connect(ready)
        self.peaks_task.failed.connect(lambda _m: self.timeline.set_loading(False))
        self.peaks_task.start()

    def import_captions(self):
        if self.busy():
            return
        start = os.path.dirname(self.media.path) if self.media else self.settings.value("last_dir", "")
        path, _ = QFileDialog.getOpenFileName(self, "Import captions", start, CAPTION_FILTER)
        if path:
            self.load_captions(path)

    def load_captions(self, path: str):
        try:
            cues = load_caption_file(path)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Could not read the file.\n\n{e}")
            return
        if not cues:
            QMessageBox.warning(self, APP_NAME, "No captions were found in that file.")
            return
        self.raw_cues = cues
        self.raw_words = False
        self.cues = fix_timing([Cue(c.start, c.end, c.text) for c in cues],
                               ReflowOptions(min_duration=0.1, max_duration=3600))
        self.refresh_table()
        if not self.ed_name.text():
            self.ed_name.setText(os.path.splitext(os.path.basename(path))[0])
        self.set_status(f"Imported {len(cues)} captions from {os.path.basename(path)}")
        self.update_state()

    # ------------------------------------------------------------ tasks

    def busy(self) -> bool:
        return bool(self.task and self.task.isRunning())

    def run_task(self, fn, on_done, live=None):
        self.task = Task(fn, self)
        self.task.progress.connect(self.on_progress)
        if live:
            self.task.live.connect(live)
        self.task.finished_ok.connect(lambda r: (self.end_task(), on_done(r)))
        self.task.failed.connect(self.on_failed)
        self.task.cancelled.connect(lambda: (self.end_task(), self.set_status("Cancelled")))
        self.progress.setRange(0, 0)
        self.progress.show()
        self.btn_cancel.show()
        self.task.start()
        self.update_state()

    def end_task(self):
        self.progress.hide()
        self.btn_cancel.hide()
        self.btn_cancel.setEnabled(True)
        QTimer.singleShot(0, self.update_state)

    def cancel_task(self):
        if self.task:
            self.btn_cancel.setEnabled(False)
            self.set_status("Cancelling…")
            self.task.job.cancel()

    def on_progress(self, status: str, frac):
        if frac is None:
            self.progress.setRange(0, 0)
            self.set_status(status + "…")
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(frac * 1000))
            self.set_status(f"{status}…  {int(frac * 100)}%")

    def on_failed(self, message: str):
        self.end_task()
        self.set_status("Failed")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Warning)
        box.setWindowTitle(APP_NAME)
        head, _, rest = message.partition("\n\n")
        box.setText(head)
        if rest:
            box.setDetailedText(rest)
        box.exec()

    def set_status(self, text: str):
        self.lbl_status.setText(text)

    # ------------------------------------------------------------ transcribe

    def reflow_options(self) -> ReflowOptions:
        return ReflowOptions(
            max_chars=self.spn_chars.value(), max_lines=self.spn_lines.value(),
            min_duration=self.spn_min.value(), max_duration=self.spn_max.value(),
            uppercase=self.chk_upper.isChecked(), strip_music=self.chk_music.isChecked())

    def start_transcribe(self):
        if self.busy() or not self.media:
            return
        if self.cues and QMessageBox.question(
                self, APP_NAME, "Replace the current captions with a new transcription?"
        ) != QMessageBox.Yes:
            return
        opt = self.whisper_options()
        media, ffmpeg = self.media, self.ffmpeg_path
        words = opt.word_timing
        self._save_options()

        def work(job, progress, live):
            return engine.transcribe(job, ffmpeg, media, opt, progress, live)

        def done(cues):
            self.set_cues_from_raw(cues, words=words)
            self.set_status(f"Transcription finished: {len(self.cues)} captions")
            if not cues:
                QMessageBox.information(self, APP_NAME, "Whisper did not find any speech in this file.")

        self.run_task(work, done, live=lambda cues: self.set_cues_from_raw(cues, live=True, words=words))

    def whisper_options(self) -> engine.WhisperOptions:
        return engine.WhisperOptions(
            model=self.cmb_model.currentData() or "", language=self.cmb_lang.currentData(),
            queue=self.spn_queue.value(), use_gpu=self.chk_gpu.isChecked(),
            vad_model=self.settings.value("vad_model", "") or "",
            word_timing=self.chk_words.isChecked() and self.caps.whisper_words,
            translate=self.chk_translate.isChecked() and self.caps.whisper_translate)

    def rules(self):
        return parse_rules(self.settings.value("word_list", "") or "")

    def current_spec(self) -> pipeline.Spec:
        """The window's settings as one job description (export, batch queue)."""
        return pipeline.Spec(
            whisper=self.whisper_options(), reflow=self.reflow_options(), rules=self.rules(),
            formats=[k for k, c in self.fmt_checks.items() if c.isChecked()],
            video=self.video_options(any_media=True),
            position=self.cmb_pos.currentData(), mode=self.cmb_mode.currentData(),
            outdir=self.ed_outdir.text().strip(),
            translate_from=self.spoken_language(), second_lang=self.second_language(),
            keep_terms=self.keep_terms(),
            check=CheckOptions(max_cps=float(self.settings.value("check_cps", 20))))

    def spoken_language(self) -> str:
        """The language the captions are in (Whisper's own translation always gives English)."""
        lang = "en" if self.chk_translate.isChecked() else (self.cmb_lang.currentData() or "en")
        return lang if lang in translate.CODES else "en"

    def second_language(self) -> str:
        lang = self.cmb_second.currentData() or ""
        return lang if lang != self.spoken_language() else ""

    def second_name(self) -> str:
        return translate.language_name(self.cmb_second.currentData() or "") or "second-language"

    def keep_terms(self) -> List[str]:
        return translate.keep_terms(self.settings.value("keep_terms", "") or "", self.rules())

    def set_second(self, lang: str):
        """Choose the second language without asking about translations that are already there."""
        self.second_shown = None
        self.cmb_second.setCurrentIndex(max(0, self.cmb_second.findData(lang or "")))
        self.second_shown = self.cmb_second.currentData() or ""
        self.show_second()

    def show_second(self):
        on = bool(self.cmb_second.currentData())
        self.table.setColumnHidden(6, not on)
        item = self.table.horizontalHeaderItem(6)
        if item and on:
            item.setText(self.second_name().upper())
        self.ed_text2.setVisible(on)
        self.ed_text2.setPlaceholderText(f"{self.second_name()} for this caption" if on else "")
        self.table.resizeRowsToContents()

    def second_changed(self, *_):
        if self.second_shown is None:               # being set by the program
            return
        lang = self.cmb_second.currentData() or ""
        if lang == self.second_shown:
            return
        have = sum(1 for c in self.cues if c.text2.strip())
        if have:
            old = translate.language_name(self.second_shown)
            if QMessageBox.question(self, APP_NAME, f"{have} captions have {old} text. Changing the second "
                                    f"language removes it.\n\nRemove the {old} text?") != QMessageBox.Yes:
                self.set_second(self.second_shown)
                return
            for c in self.cues:
                c.text2 = ""
        self.second_shown = lang
        self.show_second()
        self.refresh_table()
        self.update_state()

    def prepare_translation(self, what: str) -> bool:
        """Everything to settle with the user before a translation starts."""
        if not self.require_pro(what):
            return False
        problem = translate.available()
        if problem:
            QMessageBox.warning(self, APP_NAME, problem)
            return False
        if not translate.best_installed():
            m = translate.MODELS[0]
            if QMessageBox.question(
                    self, APP_NAME, "Translating needs a translation model, which is not on this computer yet.\n\n"
                    f"Download it now ({m.size / 1e9:.1f} GB)? It is only downloaded once, and the "
                    "translation itself runs on this computer.") != QMessageBox.Yes:
                return False
        self.gpu_wanted = self.offer_gpu()
        return True

    def offer_gpu(self) -> bool:
        """Ask once whether to fetch NVIDIA's library so translation runs on the graphics card."""
        if translate.gpu_ready() or self.settings.value("gpu_translate_ask", "true") != "true":
            return False
        if not translate.gpu_possible():
            return False
        box = QMessageBox(QMessageBox.Question, APP_NAME,
                          "This computer has an NVIDIA graphics card. Translation runs about ten times faster "
                          "on it, but needs NVIDIA's cuBLAS library, which is not part of this program.\n\n"
                          f"Download it from NVIDIA's package now ({translate.CUBLAS_SIZE / 1e6:.0f} MB, once)?",
                          parent=self)
        yes = box.addButton("Download", QMessageBox.AcceptRole)
        box.addButton("Not now", QMessageBox.RejectRole)
        never = box.addButton("Don't ask again", QMessageBox.DestructiveRole)
        box.exec()
        if box.clickedButton() is never:
            self.settings.setValue("gpu_translate_ask", "false")
        return box.clickedButton() is yes

    def translate_second_now(self):
        lang = self.second_language()
        if self.busy() or not self.cues or not lang:
            return
        have = sum(1 for c in self.cues if c.text2.strip())
        everything = True
        if have:
            box = QMessageBox(QMessageBox.Question, APP_NAME,
                              f"{have} of {len(self.cues)} captions already have {self.second_name()} text.",
                              parent=self)
            missing = box.addButton("Only the missing ones", QMessageBox.AcceptRole)
            again = box.addButton("Translate all again", QMessageBox.DestructiveRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() not in (missing, again):
                return
            everything = box.clickedButton() is again
        if not self.prepare_translation("A second language"):
            return
        self.record_history(force=True)
        cues = [Cue(c.start, c.end, c.text, c.position, c.text2) for c in self.cues]
        spec, gpu = self.current_spec(), self.gpu_wanted

        def work(job, progress, live):
            n = pipeline.fill_second(job, cues, spec, progress, download=True, everything=everything, gpu=gpu)
            return [c.text2 for c in cues], n

        def done(result):
            texts, n = result
            if len(texts) == len(self.cues):
                for c, t in zip(self.cues, texts):
                    c.text2 = t
            self.refresh_table()
            self.record_history(force=True)
            self.set_status(f"Translated {n} captions to {self.second_name()} on the {translate.device_used}"
                            "  ·  check them in the table  ·  Ctrl+Z to go back")

        self.run_task(work, done)

    def set_cues_from_raw(self, raw: List[Cue], live: bool = False, words: bool = False):
        self.raw_cues = raw
        self.raw_words = words
        self.cues = reflow(apply_rules(raw, self.rules(), words), self.reflow_options(), words)
        self.refresh_table(scroll_end=live)
        if not live:
            self.update_state()

    def apply_formatting(self):
        if not self.raw_cues or self.busy():
            return
        if any(c.text2.strip() for c in self.cues) and QMessageBox.question(
                self, APP_NAME, "Formatting again builds the captions afresh from the transcript, so the "
                f"{self.second_name()} text and any edits to it are removed.\n\nFormat again?") != QMessageBox.Yes:
            return
        self.cues = reflow(apply_rules(self.raw_cues, self.rules(), self.raw_words),
                           self.reflow_options(), self.raw_words)
        self.refresh_table()
        self.set_status(f"Formatted into {len(self.cues)} captions")
        self.update_state()

    # ------------------------------------------------------------ table

    def _row_items(self, i: int, c: Cue):
        chars = sum(len(l) for l in c.lines)
        cps = chars / c.duration if c.duration > 0 else 0
        vals = [str(i + 1), fmt_time(c.start), fmt_time(c.end), f"{c.duration:.2f}s", f"{cps:.0f}", c.text,
                c.text2]
        wide2 = any(len(l) > 32 for l in c.lines2) or len(c.lines2) > 4
        too_long = any(len(l) > self.spn_chars.value() for l in c.lines) or \
            len(c.lines) > self.spn_lines.value()
        for col, v in enumerate(vals):
            item = self.table.item(i, col)
            if item is None:
                item = QTableWidgetItem()
                self.table.setItem(i, col, item)
            item.setText(v)
            if col < 5:
                item.setFont(QFont("Consolas", 9))
                item.setForeground(QColor(theme.MUTED))
            if col == 4:
                item.setForeground(QColor(theme.BAD if cps > 20 else theme.MUTED))
            if col == 5:
                item.setForeground(QColor(theme.WARN if too_long else theme.TEXT))
            if col == 6:
                item.setForeground(QColor(theme.WARN if wide2 else theme.CYAN))

    def refresh_table(self, scroll_end: bool = False):
        self.cues.sort(key=lambda c: c.start)
        self.starts = [c.start for c in self.cues]
        self.table.blockSignals(True)
        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(self.cues))
        for i, c in enumerate(self.cues):
            self._row_items(i, c)
        self.table.resizeRowsToContents()
        self.table.setUpdatesEnabled(True)
        self.table.blockSignals(False)
        if scroll_end and self.cues:
            self.table.scrollToBottom()
        self.timeline.set_cues(self.cues)
        self.update_stats()
        self.on_select()

    def update_stats(self):
        n = len(self.cues)
        if not n:
            self.lbl_stats.setText("No captions yet")
            return
        mc, ml = self.spn_chars.value(), self.spn_lines.value()
        over = sum(1 for c in self.cues if any(len(l) > mc for l in c.lines) or len(c.lines) > ml)
        text = f"{n} captions"
        if over:
            text += f"  ·  <span style='color:{theme.WARN}'>{over} too wide</span>"
        self.lbl_stats.setText(text)

    def selected_rows(self) -> List[int]:
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def current_row(self) -> int:
        rows = self.selected_rows()
        return rows[0] if rows else -1

    def on_select(self):
        row = self.current_row()
        self.loading_editor = True
        ok = 0 <= row < len(self.cues)
        for w in (self.ed_start, self.ed_end, self.ed_text, self.ed_text2, self.cmb_cue_pos):
            w.setEnabled(ok)
        self.timeline.set_selected(row if ok else -1)
        if ok:
            c = self.cues[row]
            self.cmb_cue_pos.setCurrentIndex(max(0, self.cmb_cue_pos.findData(c.position)))
            self.ed_start.setText(fmt_time(c.start))
            self.ed_end.setText(fmt_time(c.end))
            if self.ed_text.toPlainText() != c.text:
                self.ed_text.setPlainText(c.text)
            if self.ed_text2.toPlainText() != c.text2:
                self.ed_text2.setPlainText(c.text2)
            self.update_count()
            if self.table.hasFocus() and not (self.player and
                                              self.player.playbackState() == QMediaPlayer.PlayingState):
                self.seek_to_row(row)
        else:
            self.ed_start.clear()
            self.ed_end.clear()
            self.ed_text.clear()
            self.ed_text2.clear()
            self.lbl_count.setText("")
        self.loading_editor = False

    def update_count(self):
        mc = self.spn_chars.value()
        parts = []
        for i, l in enumerate(self.ed_text.toPlainText().split("\n")):
            col = theme.WARN if len(l) > mc else theme.MUTED
            parts.append(f"<span style='color:{col}'>L{i + 1}: {len(l)}/{mc}</span>")
        self.lbl_count.setText("  ".join(parts))

    def editor_text_changed(self):
        if self.loading_editor:
            return
        row = self.current_row()
        if not (0 <= row < len(self.cues)):
            return
        self.cues[row].text = self.ed_text.toPlainText().strip("\n")
        self.table.blockSignals(True)
        self._row_items(row, self.cues[row])
        self.table.resizeRowToContents(row)
        self.table.blockSignals(False)
        self.update_count()
        self.update_stats()
        self.stage._text = None
        self.on_position(int(self.position() * 1000))

    def editor_text2_changed(self):
        row = self.current_row()
        if self.loading_editor or not (0 <= row < len(self.cues)):
            return
        self.cues[row].text2 = self.ed_text2.toPlainText().strip("\n")
        self.table.blockSignals(True)
        self._row_items(row, self.cues[row])
        self.table.resizeRowToContents(row)
        self.table.blockSignals(False)

    def editor_position_changed(self):
        row = self.current_row()
        if self.loading_editor or not (0 <= row < len(self.cues)):
            return
        self.cues[row].position = self.cmb_cue_pos.currentData()
        self.stage._text = None
        self.on_position(int(self.position() * 1000))

    def timeline_selected(self, i: int):
        if 0 <= i < len(self.cues) and i != self.current_row():
            self.table.selectRow(i)
            self.table.scrollToItem(self.table.item(i, 0))

    def timeline_changed(self, i: int):
        if 0 <= i < len(self.cues):
            cue = self.cues[i]
            self.refresh_table()
            self.select_cue(cue)

    def editor_times_changed(self):
        if self.loading_editor:
            return
        row = self.current_row()
        if not (0 <= row < len(self.cues)):
            return
        c = self.cues[row]
        s, e = parse_time(self.ed_start.text()), parse_time(self.ed_end.text())
        if s is None or e is None or e <= s:
            self.on_select()
            return
        if abs(s - c.start) < 0.0005 and abs(e - c.end) < 0.0005:
            return
        c.start, c.end = s, e
        self.refresh_table()
        self.select_cue(c)

    def select_cue(self, cue: Cue):
        for i, c in enumerate(self.cues):
            if c is cue:
                self.table.selectRow(i)
                self.table.scrollToItem(self.table.item(i, 0))
                return

    def set_edge_to_playhead(self, start: bool):
        row = self.current_row()
        if not (0 <= row < len(self.cues)):
            return
        c, t = self.cues[row], self.position()
        if start and t < c.end:
            c.start = t
        elif not start and t > c.start:
            c.end = t
        else:
            return
        self.refresh_table()
        self.select_cue(c)

    def add_cue(self):
        t = self.position()
        row = self.current_row()
        if not self.media and row >= 0:
            t = self.cues[row].end
        cue = Cue(t, t + 2.0, "New caption")
        self.cues.append(cue)
        self.refresh_table()
        self.select_cue(cue)
        self.ed_text.setFocus()
        self.ed_text.selectAll()
        self.update_state()

    def delete_cues(self):
        rows = self.selected_rows()
        if not rows:
            return
        for r in reversed(rows):
            del self.cues[r]
        self.refresh_table()
        if self.cues:
            self.table.selectRow(min(rows[0], len(self.cues) - 1))
        self.update_state()

    def split_cue(self):
        row = self.current_row()
        if not (0 <= row < len(self.cues)):
            return
        c = self.cues[row]
        text = self.ed_text.toPlainText()
        pos = self.ed_text.textCursor().position()
        a, b = text[:pos].strip(), text[pos:].strip()
        if not a or not b:
            words = text.split()
            if len(words) < 2:
                return
            a, b = " ".join(words[:len(words) // 2]), " ".join(words[len(words) // 2:])
        mid = c.start + c.duration * len(a) / max(1, len(a) + len(b))
        w2 = c.text2.split()                            # the second language is split at the same proportion
        k = round(len(w2) * len(a) / max(1, len(a) + len(b))) if len(w2) > 1 else len(w2)
        k = min(max(k, 1), len(w2) - 1) if len(w2) > 1 else k
        second = Cue(mid, c.end, b, c.position, " ".join(w2[k:]))
        c.end, c.text, c.text2 = mid, a, " ".join(w2[:k])
        self.cues.insert(row + 1, second)
        self.refresh_table()
        self.select_cue(c)
        self.on_select()

    def merge_cue(self):
        row = self.current_row()
        if not (0 <= row < len(self.cues) - 1):
            return
        a, b = self.cues[row], self.cues[row + 1]
        a.text = a.text.rstrip() + "\n" + b.text.lstrip()
        a.text2 = "\n".join(t for t in (a.text2.strip(), b.text2.strip()) if t)
        a.end = b.end
        del self.cues[row + 1]
        self.refresh_table()
        self.select_cue(a)
        self.on_select()

    def shift_all(self):
        if not self.cues:
            return
        off, ok = QInputDialog.getDouble(self, "Shift times",
                                         "Seconds to move all captions (negative = earlier):",
                                         0.0, -3600.0, 3600.0, 3)
        if ok and off:
            self.cues = shift(self.cues, off)
            self.raw_cues = shift(self.raw_cues, off)
            self.refresh_table()
            self.update_state()

    # ------------------------------------------------------------ undo

    def _snapshot(self):
        return tuple((c.start, c.end, c.text, c.position, c.text2) for c in self.cues)

    def reset_history(self):
        self.history, self.hist_i, self.hist_typing = [self._snapshot()], 0, None
        self._history_buttons()

    def _history_buttons(self):
        self.btn_undo.setEnabled(self.hist_i > 0 and not self.busy())
        self.btn_redo.setEnabled(self.hist_i < len(self.history) - 1 and not self.busy())

    def record_history(self, force: bool = False):
        """Notice a change to the captions and keep it as an undo step (runs a few times a second)."""
        if self.busy() or (not force and QApplication.mouseButtons() != Qt.NoButton):
            return
        snap, cur = self._snapshot(), self.history[self.hist_i]
        if snap == cur:
            return
        changed = [i for i, (a, b) in enumerate(zip(snap, cur)) if a != b] if len(snap) == len(cur) else []
        typing = len(changed) == 1 and snap[changed[0]][:2] == cur[changed[0]][:2]
        now = time.monotonic()
        last = self.hist_typing
        if (typing and last and last[0] == changed[0] and now - last[1] < 1.5
                and 0 < self.hist_i == len(self.history) - 1):
            self.history[self.hist_i] = snap                  # same burst of typing: one step
        else:
            del self.history[self.hist_i + 1:]
            self.history.append(snap)
            del self.history[:-200]
            self.hist_i = len(self.history) - 1
        self.hist_typing = (changed[0], now) if typing else None
        self._history_buttons()

    def _restore(self, step: int):
        if self.busy():
            return
        self.record_history(force=True)
        i = self.hist_i + step
        if not (0 <= i < len(self.history)):
            return
        row = self.current_row()
        self.hist_i, self.hist_typing = i, None
        self.cues = [Cue(*t) for t in self.history[i]]
        self.refresh_table()
        if self.cues and row >= 0:
            self.table.selectRow(min(row, len(self.cues) - 1))
        self.update_state()
        self._history_buttons()
        self.set_status(("Undo" if step < 0 else "Redo") + f"  ·  {len(self.cues)} captions")

    def undo(self):
        self._restore(-1)

    def redo(self):
        self._restore(1)

    # ------------------------------------------------------------ speakers

    def mark_speaker(self, name):
        """Put >> (and a name) in front of the selected captions; None takes it off."""
        rows = [r for r in self.selected_rows() if r < len(self.cues)]
        if not rows or self.busy():
            return
        for r in rows:
            self.cues[r].text = set_speaker(self.cues[r].text, name, self.spn_chars.value())
        self.refresh_table()
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        for r in rows:
            self.table.selectRow(r)
        self.table.setSelectionMode(mode)
        self.stage._text = None
        self.on_position(int(self.position() * 1000))

    def name_speaker(self):
        if not self.selected_rows() or self.busy():
            return
        known = [n for n in (self.settings.value("speakers", "") or "").split("\n") if n]
        name, ok = QInputDialog.getItem(self, "Speaker name", "Name shown in front of the caption:", known, 0, True)
        name = name.strip().rstrip(":")
        if not ok or not name:
            return
        self.settings.setValue("speakers", "\n".join([name] + [n for n in known if n != name][:11]))
        self.mark_speaker(name)

    # ------------------------------------------------------------ projects

    def confirm_discard(self) -> bool:
        """Ask before throwing away captions that were never saved or exported."""
        if not self.unsaved_work() or getattr(self, "skip_save_prompt", False):
            return True
        ask = QMessageBox.question(
            self, APP_NAME, "The current captions have not been saved or exported.\n\nSave them as a project first?",
            QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
        if ask == QMessageBox.Cancel:
            return False
        return ask == QMessageBox.Discard or self.save_project()

    def project_options(self) -> dict:
        return {"max_chars": self.spn_chars.value(), "max_lines": self.spn_lines.value(),
                "min_dur": self.spn_min.value(), "max_dur": self.spn_max.value(),
                "upper": self.chk_upper.isChecked(), "strip_music": self.chk_music.isChecked(),
                "position": self.cmb_pos.currentData(), "mode": self.cmb_mode.currentData(),
                "second_lang": self.cmb_second.currentData() or ""}

    def to_project(self) -> project.Project:
        return project.Project(media=self.media.path if self.media else "", raw=self.raw_cues,
                               raw_words=self.raw_words, cues=self.cues, options=self.project_options(),
                               name=self.ed_name.text().strip())

    def save_project(self, ask: bool = False) -> bool:
        if not self.cues:
            return False
        path = self.project_path
        if ask or not path:
            start = self.project_path or os.path.join(
                self.ed_outdir.text().strip() or (os.path.dirname(self.media.path) if self.media else ""),
                (self.ed_name.text().strip() or "captions") + project.EXT)
            path, _ = QFileDialog.getSaveFileName(self, "Save project", start, project.FILTER)
            if not path:
                return False
        try:
            project.save(self.to_project(), path)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Could not save the project.\n\n{e}")
            return False
        self.project_path = os.path.normpath(path)
        self.saved_state = self.state_key()
        project.clear_autosave()
        self.set_status(f"Saved {os.path.basename(path)}")
        return True

    def open_project_dialog(self):
        if self.busy():
            return
        start = os.path.dirname(self.project_path) or self.settings.value("last_dir", "")
        path, _ = QFileDialog.getOpenFileName(self, "Open project", start, project.FILTER)
        if path:
            self.open_project(os.path.normpath(path))

    def open_project(self, path: str, recovered: bool = False) -> bool:
        if self.busy() or not self.confirm_discard():
            return False
        try:
            proj = project.load(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, APP_NAME, f"Could not open the project.\n\n{e}")
            return False
        self.saved_state = None                       # nothing to protect while loading
        self.cues = []
        if proj.media and os.path.isfile(proj.media):
            self.open_media(proj.media, keep_captions=True)
        elif proj.media:
            QMessageBox.information(self, APP_NAME, "The video for this project was not found:\n\n"
                                    f"{proj.media}\n\nThe captions are loaded; open the video to preview them.")
        o = proj.options
        for spin, key in ((self.spn_chars, "max_chars"), (self.spn_lines, "max_lines"),
                          (self.spn_min, "min_dur"), (self.spn_max, "max_dur")):
            if key in o:
                spin.setValue(type(spin.value())(o[key]))
        if "upper" in o:
            self.chk_upper.setChecked(bool(o["upper"]))
        if "strip_music" in o:
            self.chk_music.setChecked(bool(o["strip_music"]))
        self.cmb_pos.setCurrentIndex(max(0, self.cmb_pos.findData(o.get("position", "bottom"))))
        self.cmb_mode.setCurrentIndex(max(0, self.cmb_mode.findData(o.get("mode", "popon"))))
        if "second_lang" in o or any(c.text2 for c in proj.cues):
            self.set_second(str(o.get("second_lang") or "") or ("es" if any(c.text2 for c in proj.cues) else ""))
        self.raw_cues, self.raw_words, self.cues = proj.raw, proj.raw_words, proj.cues
        if proj.name:
            self.ed_name.setText(proj.name)
        self.project_path = "" if recovered else os.path.normpath(path)
        self.refresh_table()
        self.saved_state = None if recovered else self.state_key()
        self.reset_history()
        self.set_status(("Recovered " if recovered else "Opened ") + f"{len(self.cues)} captions")
        self.update_state()
        return True

    def autosave(self):
        """Keep a recovery copy of unsaved work (every 20 seconds)."""
        if self.busy() or not self.unsaved_work():
            return
        key = self.state_key()
        if key == getattr(self, "_autosaved", None):
            return
        try:
            project.save(self.to_project(), project.autosave_path())
            self._autosaved = key
        except OSError:
            pass

    def offer_recovery(self):
        path = project.autosave_path()
        if not os.path.isfile(path) or self.cues:
            return
        ask = QMessageBox.question(self, APP_NAME, "SI Caption Studio did not close normally last time.\n\n"
                                   "Recover the captions you were working on?")
        if ask == QMessageBox.Yes:
            self.open_project(path, recovered=True)
        project.clear_autosave()

    # ------------------------------------------------------------ tools

    def open_translate(self):
        if self.busy() or not self.cues:
            if not self.cues:
                self.set_status("Transcribe or import captions first, then translate them")
            return
        if self.require_pro("Translation into other languages"):
            dialogs.TranslateDialog(self).exec()

    def open_batch(self):
        if self.busy() or not self.require_pro("The batch queue"):
            return
        self._save_options()
        dialogs.BatchDialog(self).exec()

    def open_check(self):
        if self.check_dialog is not None:
            self.check_dialog.close()
        self.check_dialog = dialogs.CheckDialog(self)
        self.check_dialog.show()

    def edit_word_list(self):
        dlg = dialogs.WordListDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        self.settings.setValue("word_list", dlg.text())
        self.settings.setValue("keep_terms", dlg.keep_text())
        if dlg.apply_now.isChecked() and self.cues:
            rules = self.rules()
            n = 0
            for c in self.cues:
                new = replace_text(c.text, rules)
                if new != c.text:
                    c.text, n = new, n + 1
            self.refresh_table()
            self.set_status(f"Word list saved; {n} caption(s) corrected")
        else:
            self.set_status("Word list saved")

    def find_replace(self):
        if not self.cues or self.busy():
            return
        dlg = dialogs.ReplaceDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.find.text():
            return
        import re
        find, repl = dlg.find.text(), dlg.repl.text()
        body = re.escape(find)
        if dlg.whole.isChecked():
            body = (r"(?<!\w)" if find[:1].isalnum() else "") + body + (r"(?!\w)" if find[-1:].isalnum() else "")
        pat = re.compile(body, 0 if dlg.case.isChecked() else re.I)
        n = 0
        for c in self.cues:
            new, k = pat.subn(lambda m: repl, c.text)
            if k:
                c.text, n = new, n + k
        self.cues = [c for c in self.cues if c.text.strip()]
        if dlg.remember.isChecked():
            old = self.settings.value("word_list", "") or ""
            self.settings.setValue("word_list", (old + "\n" if old else "") + f"{find} => {repl}")
        self.refresh_table()
        self.update_state()
        self.set_status(f"Replaced {n} occurrence(s)")

    # ------------------------------------------------------------ export

    def video_options(self, any_media: bool = False) -> Optional[engine.VideoOptions]:
        if not any_media and not (self.media and self.media.has_video):
            return None
        if not (self.chk_sei.isChecked() or self.chk_soft.isChecked() or self.chk_burn.isChecked()):
            return None
        return engine.VideoOptions(
            container=self.cmb_container.currentData(), sei=self.chk_sei.isChecked(),
            with_708=self.chk_708.isChecked(), soft_track=self.chk_soft.isChecked(),
            burn_in=self.chk_burn.isChecked(), encoder=self.cmb_encoder.currentData() or "copy",
            quality=self.spn_quality.value(), position=self.cmb_pos.currentData(),
            mode=self.cmb_mode.currentData(), style=self.burn_style,
            burn_lang=self.cmb_burn.currentData() if self.second_language() else "first")

    def update_state(self, *_):
        busy = self.busy()
        has_media = self.media is not None
        has_video = bool(has_media and self.media.has_video)
        has_cues = bool(self.cues)
        self.btn_open.setEnabled(not busy)
        self.btn_import.setEnabled(not busy)
        self.btn_transcribe.setEnabled(not busy and has_media and self.caps.whisper
                                       and bool(self.cmb_model.currentData()) and bool(self.media.acodec))
        if has_media and not self.caps.whisper:
            self.btn_transcribe.setToolTip("This FFmpeg build has no Whisper filter - see Settings")
        elif not self.cmb_model.currentData():
            self.btn_transcribe.setToolTip("Choose a Whisper model file first")
        else:
            self.btn_transcribe.setToolTip("")
        self.btn_reflow.setEnabled(not busy and bool(self.raw_cues))
        for b in self.tool_buttons:
            b.setEnabled(not busy)
        self.chk_words.setEnabled(self.caps.whisper_words)
        self.chk_translate.setEnabled(self.caps.whisper_translate)
        self.btn_batch.setEnabled(not busy and self.caps.whisper)
        self.btn_project.setEnabled(not busy)
        self.act_save.setEnabled(bool(self.cues))
        self.act_save_as.setEnabled(bool(self.cues))
        for w in (self.chk_sei, self.chk_soft, self.chk_burn, self.cmb_container):
            w.setEnabled(has_video)
        self.chk_708.setEnabled(has_video and self.chk_sei.isChecked())
        second = self.second_language()
        self.cmb_second.setEnabled(not busy)
        self.btn_second.setEnabled(not busy and has_cues and bool(second))
        self.cmb_burn.setEnabled(has_video and self.chk_burn.isChecked() and bool(second))
        opt = self.video_options()
        container = self.cmb_container.currentData()
        self.chk_soft.setEnabled(has_video and container != "ts")
        note = ""
        encoding = False
        if opt:
            enc = opt.encoder
            if opt.burn_in and enc == "copy":
                note = "Burning in needs a re-encode: NVENC H.264 will be used."
                encoding = True
            elif opt.sei and enc == "copy" and self.media.vcodec not in ("h264", "hevc"):
                note = (f"{self.media.vcodec.upper()} cannot carry embedded captions, so the video "
                        "will be re-encoded to H.264.")
                encoding = True
            elif enc == "copy":
                note = "The original video and audio are kept bit-for-bit; only caption data is added."
            else:
                encoding = True
            if opt.sei and self.spn_chars.value() > 32:
                note += "\nCEA-608 lines longer than 32 characters are re-wrapped."
            if opt.sei and second and not cea608.can_carry(second):
                note += f"\nCEA-608 cannot show {self.second_name()}: it goes in 708 service 2 only, not CC3."
        self.cmb_encoder.setEnabled(has_video and opt is not None)
        self.spn_quality.setEnabled(has_video and opt is not None and (encoding or
                                    (self.cmb_encoder.currentData() or "copy") != "copy"))
        self.lbl_video_note.setText(note)
        self.lbl_video_note.setVisible(bool(note))
        any_format = any(c.isChecked() for c in self.fmt_checks.values())
        self.btn_export.setEnabled(not busy and has_cues and (any_format or opt is not None))

    def browse_outdir(self):
        start = self.ed_outdir.text() or (os.path.dirname(self.media.path) if self.media else "")
        path = QFileDialog.getExistingDirectory(self, "Output folder", start)
        if path:
            self.ed_outdir.setText(os.path.normpath(path))

    def start_export(self):
        if self.busy() or not self.cues:
            return
        self.update_state()
        if not self.btn_export.isEnabled():
            return
        outdir = self.ed_outdir.text().strip() or (os.path.dirname(self.media.path) if self.media else "")
        if not outdir:
            outdir = QFileDialog.getExistingDirectory(self, "Output folder")
            if not outdir:
                return
            self.ed_outdir.setText(os.path.normpath(outdir))
        name = self.ed_name.text().strip() or "captions"
        try:
            os.makedirs(outdir, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, APP_NAME, f"Cannot use that output folder.\n\n{e}")
            return

        keys = [k for k, c in self.fmt_checks.items() if c.isChecked()]
        targets = [(k, os.path.join(outdir, name + formats.FORMATS[k].ext)) for k in keys]
        second_lang = self.second_language()
        self.gpu_wanted = False
        if second_lang:
            if any(c.text.strip() and not c.text2.strip() for c in self.cues) \
                    and not self.prepare_translation("A second language"):
                return
            targets += [(k, os.path.join(outdir, f"{name}.{second_lang}{formats.FORMATS[k].ext}"))
                        for k in keys if k != "mcc" and (k != "scc" or cea608.can_carry(second_lang))]
            if "scc" in keys and cea608.can_carry(second_lang):
                targets.append(("scc", os.path.join(outdir, f"{name}.{self.spoken_language()}-{second_lang}.scc")))
        vopt = self.video_options()
        video_out = None
        if vopt:
            video_out = os.path.join(outdir, f"{name}_captioned.{vopt.container}")
            if os.path.normcase(video_out) == os.path.normcase(self.media.path):
                video_out = os.path.join(outdir, f"{name}_captioned_1.{vopt.container}")
        existing = [p for _, p in targets if os.path.exists(p)]
        if video_out and os.path.exists(video_out):
            existing.append(video_out)
        if existing:
            names = "\n".join(os.path.basename(p) for p in existing)
            if QMessageBox.question(self, APP_NAME, f"These files already exist and will be replaced:\n\n{names}"
                                    ) != QMessageBox.Yes:
                return

        rows = [i for i, c in enumerate(self.cues) if c.text.strip()]
        cues = [Cue(c.start, c.end, c.text, c.position, c.text2) for c in (self.cues[i] for i in rows)]
        media, ffmpeg, gpu = self.media, self.ffmpeg_path, self.gpu_wanted
        spec = self.current_spec()
        spec.video = vopt
        self._save_options()
        if self.player:
            self.player.pause()
        state = self.state_key()

        def work(job, progress, live):
            n = pipeline.fill_second(job, cues, spec, progress, download=True, gpu=gpu)
            res = pipeline.export_all(job, ffmpeg, media, cues, spec, outdir, name, progress)
            return res.written, res.verified, n, [c.text2 for c in cues]

        def done(result):
            written, verified, spanish, texts = result
            if spanish and len(self.cues) > max(rows, default=-1):       # show what was translated just now
                for i, t in zip(rows, texts):
                    self.cues[i].text2 = t
                self.refresh_table()
            self.saved_state = self.state_key() if spanish else state
            self.set_status(f"Export finished: {len(written)} file(s) in {outdir}")
            lines = "\n".join("•  " + os.path.basename(p) for p in written)
            extra = ""
            if verified is not None:
                extra = (f"\n\nVerified: {verified} closed captions were read back from the video stream."
                         if verified else
                         "\n\nNote: the embedded captions could not be read back for verification.")
            if spanish:
                extra += (f"\n\n{self.second_name()}: {spanish} captions were translated just now, unchecked. "
                          "They are in the table; have someone who reads the language check them.")
            box = QMessageBox(self)
            box.setWindowTitle(APP_NAME)
            box.setIcon(QMessageBox.Information)
            box.setText(f"Export finished.\n\n{lines}{extra}")
            openb = box.addButton("Open folder", QMessageBox.ActionRole)
            box.addButton(QMessageBox.Ok)
            box.exec()
            if box.clickedButton() is openb:
                QDesktopServices.openUrl(QUrl.fromLocalFile(outdir))

        self.run_task(work, done)


def apply_theme(app: QApplication) -> None:
    """Load the SI fonts and stylesheet (call before creating the window)."""
    theme.load_fonts()
    app.setStyleSheet(theme.stylesheet(theme.write_glyphs(tempfile.gettempdir())))


def close_unpack_screen():
    """The packaged program shows a still picture while it unpacks; take it down."""
    if sys.platform != "win32":             # only the Windows build has the unpack picture
        return
    try:
        import pyi_splash
        pyi_splash.close()
    except Exception:
        pass


def main():
    try:                                    # own taskbar icon instead of Python's
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("StreamingIdiot.SICaptionStudio")
    except Exception:
        pass
    if cli.wants_cli(sys.argv[1:]) or "--self-update" in sys.argv[1:]:
        close_unpack_screen()
    if cli.wants_cli(sys.argv[1:]):         # command-line mode: no window
        sys.exit(cli.main(sys.argv[1:]))
    if "--self-update" in sys.argv[1:]:     # update without the window, then start the new version
        try:
            rel = appupdate.latest_release()
            if rel.newer:
                appupdate.apply_and_restart(appupdate.download_update(engine.Job(), rel, lambda s, f: None))
                sys.exit(0)
        except engine.EngineError:
            sys.exit(1)
        sys.exit(0)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(theme.app_icon())
    app.setStyle("Fusion")
    theme.load_fonts()
    screen = splash.Splash(VERSION, STARTUP_STEPS)
    screen.show()
    close_unpack_screen()
    screen.step("Loading fonts and theme")
    apply_theme(app)
    screen.step("Checking your registration" if licensing.ENABLED else "Unlocking every feature for testing")
    if licensing.ENABLED:
        if not LIC.status().licensed:       # the registration window comes up: step aside for it
            screen.hide()
        if enforce(LIC, APP_NAME) is None:  # trial over and not registered
            sys.exit(0)
        screen.show()
    win = MainWindow(screen.step)
    screen.finish(win)
    QTimer.singleShot(4000, win.check_for_update)
    args = [a for a in sys.argv[1:] if os.path.isfile(a)]
    if args and args[0].lower().endswith(project.EXT):
        QTimer.singleShot(100, lambda: win.open_project(os.path.abspath(args[0])))
    elif args:
        QTimer.singleShot(100, lambda: win.open_media(os.path.abspath(args[0])))
    else:
        QTimer.singleShot(300, win.offer_recovery)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
