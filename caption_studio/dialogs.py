"""Smaller windows: batch queue, caption check, word list, find and replace."""
from __future__ import annotations

import os
from typing import List

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QComboBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from . import cues as cuemod, engine, formats, pipeline, theme, translate
from .cli import MEDIA_EXT


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("Muted")
    lab.setWordWrap(True)
    return lab


def _tool(text: str, slot, tip: str = "") -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Tool")
    b.setToolTip(tip)
    b.clicked.connect(slot)
    return b


# ---------------------------------------------------------------- batch

class BatchDialog(QDialog):
    """Transcribe and export a list of files with the main window's settings."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Batch queue")
        self.resize(860, 520)
        self.setAcceptDrops(True)
        self.files: List[str] = []
        self.folders: List[str] = []        # folders that were added whole (for watching)
        self.sizes = {}                     # new file -> size at the last look, to wait for copies to finish
        self.attempted = set()
        self.task = None
        self.current = -1
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        self.lbl_what = _muted("")
        lay.addWidget(self.lbl_what)

        row = QHBoxLayout()
        self.btn_add = _tool("Add files…", self.add_files)
        self.btn_folder = _tool("Add folder…", self.add_folder)
        self.btn_remove = _tool("Remove", self.remove_selected)
        self.btn_clear = _tool("Clear", self.clear)
        for b in (self.btn_add, self.btn_folder, self.btn_remove, self.btn_clear):
            row.addWidget(b)
        row.addStretch()
        self.chk_skip = QCheckBox("Skip files that are already done")
        self.chk_skip.setChecked(True)
        self.chk_project = QCheckBox("Save a project for each file")
        self.chk_project.setToolTip("Lets you open a file's captions later to check or correct them")
        self.chk_project.setChecked(True)
        row.addWidget(self.chk_skip)
        row.addWidget(self.chk_project)
        lay.addLayout(row)
        self.chk_watch = QCheckBox("Keep watching the added folders and caption new files as they arrive")
        self.chk_watch.setToolTip("Leave this window open. A new file is started once it has finished copying.")
        self.chk_watch.toggled.connect(self.watch_toggled)
        lay.addWidget(self.chk_watch)
        self.watch_timer = QTimer(self)
        self.watch_timer.timeout.connect(self.watch_tick)

        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["FILE", "STATUS"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Fixed)
        self.table.setColumnWidth(1, 300)
        self.table.cellDoubleClicked.connect(self.open_row)
        lay.addWidget(self.table, 1)
        lay.addWidget(_muted("Drop files or folders here. Double-click a finished file to open its project."))

        foot = QHBoxLayout()
        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("Stat")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(220)
        self.bar.setTextVisible(False)
        self.bar.hide()
        self.btn_start = QPushButton("Start")
        self.btn_start.setObjectName("Primary")
        self.btn_start.clicked.connect(self.start)
        self.btn_stop = QPushButton("Stop")
        self.btn_stop.clicked.connect(self.stop)
        self.btn_stop.hide()
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.close)
        foot.addWidget(self.lbl_status, 1)
        foot.addWidget(self.bar)
        foot.addWidget(self.btn_stop)
        foot.addWidget(self.btn_start)
        foot.addWidget(self.btn_close)
        lay.addLayout(foot)
        self.describe()
        self.refresh()

    # ---- list

    def describe(self):
        spec = self.win.current_spec()
        parts = [formats.FORMATS[k].label for k in spec.formats]
        if spec.video:
            v = spec.video
            parts.append("captioned video (" + ", ".join(
                n for n, on in (("608/708", v.sei), ("subtitle track", v.soft_track), ("burned in", v.burn_in))
                if on) + ")")
        out = spec.outdir or "beside each source file"
        self.lbl_what.setText(
            "Each file is transcribed and exported with the settings in the main window.\n"
            f"Makes: {', '.join(parts) or 'nothing selected - choose formats in the main window'}.   "
            f"Saved: {out}.")

    def add_paths(self, paths: List[str]):
        for path in paths:
            if os.path.isdir(path):
                if os.path.normpath(path) not in self.folders:
                    self.folders.append(os.path.normpath(path))
                self.add_paths([os.path.join(path, n) for n in sorted(os.listdir(path))
                                if os.path.splitext(n)[1].lower() in MEDIA_EXT and "_captioned" not in n])
            elif os.path.splitext(path)[1].lower() in MEDIA_EXT:
                path = os.path.normpath(path)
                if path not in self.files:
                    self.files.append(path)
                    r = self.table.rowCount()
                    self.table.insertRow(r)
                    item = QTableWidgetItem(os.path.basename(path))
                    item.setToolTip(path)
                    self.table.setItem(r, 0, item)
                    self.table.setItem(r, 1, QTableWidgetItem("Waiting"))
        self.refresh()

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files", self.win.settings.value("last_dir", ""),
                                                "Media files (" + " ".join("*" + e for e in sorted(MEDIA_EXT)) + ")")
        self.add_paths(paths)

    def add_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Add folder", self.win.settings.value("last_dir", ""))
        if path:
            self.add_paths([path])

    def remove_selected(self):
        for r in sorted({i.row() for i in self.table.selectionModel().selectedRows()}, reverse=True):
            del self.files[r]
            self.table.removeRow(r)
        self.refresh()

    def clear(self):
        self.files.clear()
        self.folders.clear()
        self.attempted.clear()
        self.table.setRowCount(0)
        self.refresh()

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and not self.running():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_paths([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])

    def set_status(self, row: int, text: str, colour: str = theme.TEXT):
        item = self.table.item(row, 1)
        item.setText(text)
        item.setForeground(QColor(colour))

    def open_row(self, row: int, _col: int):
        if self.running():
            return
        spec = self.win.current_spec()
        path = self.files[row]
        proj = os.path.join(spec.outdir or os.path.dirname(path),
                            os.path.splitext(os.path.basename(path))[0] + ".sicap")
        if os.path.isfile(proj):
            self.close()
            self.win.open_project(proj)

    # ---- running

    def running(self) -> bool:
        return bool(self.task and self.task.isRunning())

    def refresh(self):
        busy = self.running()
        for b in (self.btn_add, self.btn_folder, self.btn_remove, self.btn_clear, self.chk_skip, self.chk_project):
            b.setEnabled(not busy)
        self.btn_start.setVisible(not busy)
        self.btn_start.setEnabled(bool(self.files))
        self.chk_watch.setEnabled(bool(self.folders))
        self.btn_stop.setVisible(busy)
        self.bar.setVisible(busy)
        if not busy and not self.lbl_status.text():
            self.lbl_status.setText(f"{len(self.files)} file(s)" if self.files else "")

    def watching(self) -> bool:
        return self.chk_watch.isChecked() and bool(self.folders)

    def watch_toggled(self, on: bool):
        if on and self.folders:
            self.watch_timer.start(5000)
            if not self.running():
                self.lbl_status.setText(f"Watching {len(self.folders)} folder(s)")
        else:
            self.watch_timer.stop()

    def watch_tick(self):
        """Look for new files in the watched folders; start them once they stop growing."""
        if self.running() or not self.watching():
            return
        ready = []
        for folder in self.folders:
            try:
                names = sorted(os.listdir(folder))
            except OSError:
                continue
            for n in names:
                path = os.path.normpath(os.path.join(folder, n))
                if (os.path.splitext(n)[1].lower() not in MEDIA_EXT or "_captioned" in n
                        or path in self.files):
                    continue
                try:
                    size = os.path.getsize(path)
                    if size and self.sizes.get(path) == size:
                        open(path, "rb").close()              # still locked by the copy = not ready
                        ready.append(path)
                    self.sizes[path] = size
                except OSError:
                    pass
        if ready:
            self.add_paths(ready)
        if any(f not in self.attempted for f in self.files):
            self.start(quiet=True)

    def start(self, quiet: bool = False):
        from .app import Task
        win = self.win
        spec = win.current_spec()
        problem = ""
        if not spec.formats and not spec.video:
            problem = ("Choose at least one caption file format or a captioned video option in the "
                       "main window first.")
        elif not os.path.isfile(spec.whisper.model):
            problem = "Choose a Whisper model in the main window first."
        if problem:
            self.chk_watch.setChecked(False)
            if quiet:
                self.lbl_status.setText(problem)
            else:
                QMessageBox.information(self, "Batch queue", problem)
            return
        spec.project = self.chk_project.isChecked()
        skip = self.chk_skip.isChecked() or quiet
        files, ffmpeg = list(self.files), win.ffmpeg_path
        todo = [f not in self.attempted for f in files] if quiet else [True] * len(files)
        self.attempted.update(files)
        for r in range(len(files)):
            if todo[r]:
                self.set_status(r, "Waiting", theme.MUTED)

        def first_output(path: str) -> str:
            outdir = spec.outdir or os.path.dirname(path)
            stem = os.path.splitext(os.path.basename(path))[0]
            if spec.formats:
                return os.path.join(outdir, stem + formats.FORMATS[spec.formats[0]].ext)
            return os.path.join(outdir, f"{stem}_captioned.{spec.video.container}")

        def work(job, progress, live):
            done = failed = 0
            for i, path in enumerate(files):
                job.check()
                if not todo[i]:
                    continue
                if skip and os.path.exists(first_output(path)):
                    live((i, "skip", "Already done"))
                    continue
                live((i, "run", "Starting"))
                try:
                    res = pipeline.process_file(
                        job, ffmpeg, path, spec,
                        lambda s, f, i=i: live((i, "run", s if f is None else f"{s} {int(f * 100)}%",
                                                (i + (f or 0.0)) / len(files))))
                except engine.Cancelled:
                    live((i, "skip", "Stopped"))
                    raise
                except (engine.EngineError, OSError) as e:
                    failed += 1
                    live((i, "fail", str(e).split("\n")[0]))
                    continue
                done += 1
                note = f"Done - {len(res.cues)} captions"
                if res.issues:
                    note += f", {len(res.issues)} to check"
                live((i, "ok", note))
            return done, failed

        self.task = Task(work, self)
        self.task.live.connect(self.on_live)
        self.task.finished_ok.connect(lambda r: self.finish(f"Finished: {r[0]} done, {r[1]} failed"))
        self.task.failed.connect(lambda m: self.finish("Stopped by an error: " + m.split("\n")[0]))
        self.task.cancelled.connect(lambda: self.finish("Stopped"))
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.lbl_status.setText("Working…")
        self.task.start()
        self.refresh()

    def on_live(self, msg):
        row, kind, text = msg[0], msg[1], msg[2]
        colour = {"run": theme.AMBER, "ok": theme.GREEN, "fail": theme.RED, "skip": theme.MUTED}[kind]
        self.set_status(row, text, colour)
        if kind == "run":
            self.table.scrollToItem(self.table.item(row, 0))
            self.lbl_status.setText(f"File {row + 1} of {len(self.files)}")
            if len(msg) > 3:
                self.bar.setValue(int(msg[3] * 1000))

    def finish(self, text: str):
        if self.watching() and text != "Stopped":
            text += f"  ·  watching {len(self.folders)} folder(s)"
        elif text == "Stopped":
            self.chk_watch.setChecked(False)
        self.lbl_status.setText(text)
        self.refresh()

    def stop(self):
        if self.running():
            self.lbl_status.setText("Stopping…")
            self.task.job.cancel()

    def done(self, code):
        self.watch_timer.stop()
        if self.running():
            self.task.job.cancel()
            self.task.wait(5000)
        super().done(code)


# ---------------------------------------------------------------- check

class CheckDialog(QDialog):
    """Lists captions that break delivery rules; click one to jump to it."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.setWindowTitle("Caption check")
        self.resize(640, 480)
        self.setModal(False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        s = win.settings
        row = QHBoxLayout()
        self.cps = QSpinBox()
        self.cps.setRange(8, 40)
        self.cps.setValue(int(float(s.value("check_cps", 20))))
        self.cps.setSuffix(" chars/s")
        self.cps.setToolTip("Reading rate limit. 20 characters per second is a common maximum; "
                            "children's programmes use about 12.")
        self.min = QDoubleSpinBox()
        self.min.setRange(0.2, 3.0)
        self.min.setSingleStep(0.1)
        self.min.setValue(float(s.value("check_min", 0.7)))
        self.min.setSuffix(" s")
        self.gap = QSpinBox()
        self.gap.setRange(0, 12)
        self.gap.setValue(int(s.value("check_gap", 0)))
        self.gap.setSuffix(" frames")
        self.gap.setToolTip("Smallest allowed gap between captions (0 = not checked). "
                            "Some streaming services ask for 2.")
        for label, w in (("Reading rate", self.cps), ("Shortest", self.min), ("Gap", self.gap)):
            row.addWidget(_muted(label))
            row.addWidget(w)
            w.valueChanged.connect(self.run)
        row.addStretch()
        lay.addLayout(row)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(["#", "PROBLEM"])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setColumnWidth(0, 60)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.itemSelectionChanged.connect(self.jump)
        lay.addWidget(self.table, 1)
        foot = QHBoxLayout()
        self.lbl = QLabel("")
        self.lbl.setObjectName("Stat")
        foot.addWidget(self.lbl, 1)
        self.btn_fix = _tool("Fix all", self.fix_all,
                             "Re-wrap or split captions that are too wide, trim overlaps, and stretch or merge "
                             "captions that are too short or too fast. Undo with Ctrl+Z.")
        foot.addWidget(self.btn_fix)
        foot.addWidget(_tool("Check again", self.run))
        b = QPushButton("Close")
        b.clicked.connect(self.close)
        foot.addWidget(b)
        lay.addLayout(foot)
        self.issues: List[cuemod.Issue] = []
        self.run()

    def options(self) -> cuemod.CheckOptions:
        win = self.win
        return cuemod.CheckOptions(
            max_cps=self.cps.value(), max_chars=win.spn_chars.value(), max_lines=win.spn_lines.value(),
            min_duration=self.min.value(), max_duration=max(8.0, win.spn_max.value()),
            min_gap_frames=self.gap.value(), fps=float(pipeline.nominal_fps(win.media.fps if win.media else 0)),
            check_608=win.chk_sei.isChecked() or win.fmt_checks["scc"].isChecked())

    def run(self, *_):
        s = self.win.settings
        s.setValue("check_cps", self.cps.value())
        s.setValue("check_min", self.min.value())
        s.setValue("check_gap", self.gap.value())
        self.issues = cuemod.check(self.win.cues, self.options())
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.issues))
        for r, i in enumerate(self.issues):
            n = QTableWidgetItem(str(i.index + 1))
            n.setForeground(QColor(theme.MUTED))
            self.table.setItem(r, 0, n)
            self.table.setItem(r, 1, QTableWidgetItem(i.message))
        self.table.blockSignals(False)
        self.btn_fix.setEnabled(bool(self.issues) and not self.win.busy())
        captions = len({i.index for i in self.issues})
        self.lbl.setText(f"{len(self.issues)} problem(s) in {captions} of {len(self.win.cues)} captions"
                         if self.issues else f"All {len(self.win.cues)} captions pass.")

    def fix_all(self):
        win = self.win
        if win.busy() or not self.issues:
            return
        before = len(self.issues)
        win.record_history(force=True)
        win.cues = cuemod.fix_issues(win.cues, self.options())
        win.refresh_table()
        win.update_state()
        win.record_history(force=True)
        self.run()
        left = len(self.issues)
        note = f"Fixed {before - left} of {before} problem(s)."
        if left:
            note += f"  {left} left to fix by hand (usually reading rate with no free time around the caption)."
        self.lbl.setText(note)

    def jump(self):
        rows = self.table.selectionModel().selectedRows()
        if rows and rows[0].row() < len(self.issues):
            i = self.issues[rows[0].row()].index
            if i < len(self.win.cues):
                self.win.table.selectRow(i)
                self.win.table.scrollToItem(self.win.table.item(i, 0))
                self.win.seek_to_row(i)


# ---------------------------------------------------------------- word list

class WordListDialog(QDialog):
    """Saved corrections applied after every transcription."""

    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Word list")
        self.resize(560, 620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.addWidget(_muted(
            "Names and terms Whisper gets wrong. One correction per line, written as\n"
            "    what Whisper writes => what it should be\n"
            "Whole words only, any letter case. Applied after every transcription, in the batch "
            "queue and on the command line."))
        self.edit = QPlainTextEdit(win.settings.value("word_list", "") or "")
        self.edit.setStyleSheet("font-family: Consolas; font-size: 13px;")
        self.edit.setPlaceholderText("Kari Erickso => Kari Erickson\nstreaming idiot => StreamingIdiot\n"
                                     "nasa => NASA")
        lay.addWidget(self.edit, 2)
        lay.addWidget(_muted(
            "Names and terms that must not be translated, one per line (dancers, the studio, song titles). "
            "Corrections above that start with a capital letter are kept untranslated as well."))
        self.keep = QPlainTextEdit(win.settings.value("keep_terms", "") or "")
        self.keep.setStyleSheet("font-family: Consolas; font-size: 13px;")
        self.keep.setPlaceholderText("Summer Breeze\nMiss Joy\nDancers Inc")
        lay.addWidget(self.keep, 1)
        foot = QHBoxLayout()
        self.apply_now = QCheckBox("Also apply to the captions that are open now")
        self.apply_now.setChecked(bool(win.cues))
        self.apply_now.setEnabled(bool(win.cues))
        foot.addWidget(self.apply_now, 1)
        box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        foot.addWidget(box)
        lay.addLayout(foot)

    def text(self) -> str:
        return self.edit.toPlainText().strip()

    def keep_text(self) -> str:
        return self.keep.toPlainText().strip()


class ReplaceDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.setWindowTitle("Find and replace")
        self.setMinimumWidth(420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        f = QFormLayout()
        self.find = QLineEdit()
        self.repl = QLineEdit()
        f.addRow("Find", self.find)
        f.addRow("Replace with", self.repl)
        lay.addLayout(f)
        self.case = QCheckBox("Match letter case")
        self.whole = QCheckBox("Whole words only")
        self.whole.setChecked(True)
        self.remember = QCheckBox("Add to the word list (apply to future transcriptions)")
        for w in (self.case, self.whole, self.remember):
            lay.addWidget(w)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Replace all")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


# ---------------------------------------------------------------- translate

class TranslateDialog(QDialog):
    """Translate the open captions into another language with a model on this computer."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.task = None
        self.setWindowTitle("Translate captions")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(_muted(
            "Translation runs on this computer; nothing is sent to the internet. The model is downloaded "
            "once. Machine translation makes mistakes: have someone who reads the language check it."))
        s = win.settings
        form = QFormLayout()
        self.src = QComboBox()
        self.dst = QComboBox()
        for name, code in translate.LANGUAGES:
            self.src.addItem(name, code)
            self.dst.addItem(name, code)
        spoken = "en" if win.chk_translate.isChecked() else win.cmb_lang.currentData()
        self.src.setCurrentIndex(max(0, self.src.findData(spoken if spoken in translate.CODES else "en")))
        self.dst.setCurrentIndex(max(0, self.dst.findData(s.value("translate_to", "es"))))
        self.model = QComboBox()
        form.addRow("From", self.src)
        form.addRow("To", self.dst)
        form.addRow("Model", self.model)
        self.where = QComboBox()
        self.where.addItem("Beside the captions, as the second language", "beside")
        self.where.addItem("Replace the captions", "replace")
        self.where.setCurrentIndex(max(0, self.where.findData(s.value("translate_where", "beside"))))
        form.addRow("Put it", self.where)
        lay.addLayout(form)
        self.note = _muted("")
        lay.addWidget(self.note)
        self.where_note = _muted("")
        lay.addWidget(self.where_note)
        self.where.currentIndexChanged.connect(self.describe)
        foot = QHBoxLayout()
        self.lbl = QLabel("")
        self.lbl.setObjectName("Stat")
        self.bar = QProgressBar()
        self.bar.setFixedWidth(180)
        self.bar.setTextVisible(False)
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.btn_go = QPushButton("Translate")
        self.btn_go.setObjectName("Primary")
        self.btn_go.clicked.connect(self.start)
        self.btn_close = QPushButton("Close")
        self.btn_close.clicked.connect(self.reject)
        foot.addWidget(self.lbl, 1)
        foot.addWidget(self.bar)
        foot.addWidget(self.btn_go)
        foot.addWidget(self.btn_close)
        lay.addLayout(foot)
        self.fill_models(s.value("translate_model", "") or "")
        self.model.currentIndexChanged.connect(self.describe)
        self.describe()

    def fill_models(self, want: str):
        best = translate.best_installed()
        want = want if translate.by_key(want) and (translate.installed(translate.by_key(want)) or not best) \
            else (best.key if best else translate.MODELS[0].key)
        self.model.blockSignals(True)
        self.model.clear()
        for m in translate.MODELS:
            self.model.addItem(m.label + ("  ·  installed" if translate.installed(m) else "  ·  not downloaded"), m.key)
        self.model.setCurrentIndex(max(0, self.model.findData(want)))
        self.model.blockSignals(False)

    def chosen(self) -> translate.TranslationModel:
        return translate.by_key(self.model.currentData())

    def describe(self, *_):
        m = self.chosen()
        self.note.setText(m.note + ("" if translate.installed(m) else "  It is downloaded when you press Translate."))
        self.where_note.setText(
            "The captions stay as they are. The translation goes in its own column next to them, where you can "
            "correct it, and is exported as the second language." if self.where.currentData() == "beside" else
            "The translation replaces the captions in the editor, with the same timing. "
            "Ctrl+Z brings the original back.")

    def running(self) -> bool:
        return bool(self.task and self.task.isRunning())

    def start(self):
        from .app import Task
        win, m = self.win, self.chosen()
        src, dst = self.src.currentData(), self.dst.currentData()
        if src == dst:
            QMessageBox.information(self, "Translate captions", "Choose two different languages.")
            return
        problem = translate.available()
        if problem:
            QMessageBox.warning(self, "Translate captions", problem)
            return
        cues = [cuemod.Cue(c.start, c.end, c.text, c.position) for c in win.cues]
        chars, lines = win.spn_chars.value(), win.spn_lines.value()
        keep, gpu = win.keep_terms(), win.offer_gpu()
        beside = self.where.currentData() == "beside"

        def work(job, progress, live):
            if not translate.installed(m):
                translate.download_model(job, m, progress)
            if gpu:
                translate.download_gpu(job, progress)
            progress("Loading the translation model", None)
            if beside:                       # one text per caption, 608 rows hold 32 characters
                return translate.translate_second(job, m, cues, src, dst, min(32, chars), progress, keep)
            return translate.translate_cues(job, m, cues, src, dst, chars, progress, lines, keep)

        self.task = Task(work, self)
        self.task.progress.connect(self.on_progress)
        self.task.finished_ok.connect(lambda out: self.finish(out, dst, m, beside))
        self.task.failed.connect(self.fail)
        self.task.cancelled.connect(lambda: self.fail(""))
        for w in (self.src, self.dst, self.model, self.where, self.btn_go):
            w.setEnabled(False)
        self.btn_close.setText("Cancel")
        self.bar.show()
        self.task.start()

    def on_progress(self, status: str, frac):
        self.lbl.setText(status)
        self.bar.setRange(0, 0 if frac is None else 1000)
        if frac is not None:
            self.bar.setValue(int(frac * 1000))

    def fail(self, message: str):
        for w in (self.src, self.dst, self.model, self.where, self.btn_go):
            w.setEnabled(True)
        self.btn_close.setText("Close")
        self.bar.hide()
        self.lbl.setText("Stopped" if not message else "")
        self.fill_models(self.model.currentData())
        self.describe()
        if message:
            QMessageBox.warning(self, "Translate captions", message)

    def finish(self, out, dst: str, m, beside: bool = False):
        win = self.win
        win.settings.setValue("translate_to", dst)
        win.settings.setValue("translate_model", m.key)
        win.settings.setValue("translate_where", "beside" if beside else "replace")
        win.record_history(force=True)
        if beside:
            if len(out) == len(win.cues):
                for c, text in zip(win.cues, out):
                    c.text2 = text
            win.set_second(dst)
            win.refresh_table()
            win.update_state()
            win.record_history(force=True)
            win.set_status(f"Translated {len(out)} captions to {translate.language_name(dst)}, beside the "
                           "originals  ·  check them in the table  ·  Ctrl+Z to go back")
            self.task = None
            self.accept()
            return
        win.cues = out
        win.raw_cues = [cuemod.Cue(c.start, c.end, c.text, c.position) for c in out]
        win.raw_words = False
        win.refresh_table()
        win.update_state()
        win.record_history(force=True)
        name = win.ed_name.text().strip()
        stem, _, tail = name.rpartition(".")
        if stem and tail in translate.CODES:
            name = stem
        if name:
            win.ed_name.setText(f"{name}.{dst}")
        win.set_status(f"Translated {len(out)} captions to {translate.language_name(dst)}  ·  Ctrl+Z to go back")
        self.task = None
        self.accept()

    def reject(self):
        if self.running():
            self.lbl.setText("Stopping…")
            self.task.job.cancel()
            return
        super().reject()

    def done(self, code):
        if self.running():
            self.task.job.cancel()
            self.task.wait(8000)
        super().done(code)
