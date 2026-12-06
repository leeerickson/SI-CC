"""Waveform timeline: the audio, the captions as blocks and the playhead.

Click to seek, drag a block to move it, drag a block's edge to retime it,
scroll to move through time and Ctrl+scroll to zoom.
"""
from __future__ import annotations

import subprocess
from array import array
from typing import List, Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from . import engine, theme
from .cues import Cue

PEAKS_PER_SECOND = 100
_RATE = 8000


def load_peaks(job: engine.Job, ffmpeg: str, path: str, progress=None) -> array:
    """Peak level (0..255) for every 10 ms of the first audio track."""
    step = _RATE // PEAKS_PER_SECOND
    p = job.popen([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-vn", "-map", "0:a:0",
                   "-ac", "1", "-ar", str(_RATE), "-f", "s16le", "-"],
                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    peaks = array("B")
    rest = b""
    while True:
        job.check()
        block = p.stdout.read(step * 2 * 2000)
        if not block:
            break
        data = rest + block
        usable = len(data) - len(data) % (step * 2)
        rest = data[usable:]
        samples = array("h")
        samples.frombytes(data[:usable])
        for i in range(0, len(samples), step):
            chunk = samples[i:i + step]
            peaks.append(min(255, max(max(chunk), -min(chunk)) >> 7))
    p.wait()
    return peaks


class Timeline(QWidget):
    seek = Signal(float)                 # seconds
    cueSelected = Signal(int)
    cueChanged = Signal(int)             # a block was moved or retimed (on release)

    EDGE = 6                             # pixels either side of an edge that grab it

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(92)
        self.setMaximumHeight(92)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.peaks: Optional[array] = None
        self.cues: List[Cue] = []
        self.duration = 0.0
        self.position = 0.0
        self.selected = -1
        self.span = 20.0                 # seconds visible
        self.left = 0.0                  # time at the left edge
        self.follow = True
        self._drag = None                # (kind, index, grab offset, original start, original end)
        self._loading = False

    # ---- data

    def set_media(self, duration: float):
        self.duration = max(0.0, duration)
        self.peaks = None
        self.left = 0.0
        self.span = min(20.0, max(4.0, self.duration or 20.0))
        self.update()

    def set_loading(self, on: bool):
        self._loading = on
        self.update()

    def set_peaks(self, peaks: Optional[array]):
        self.peaks = peaks
        self._loading = False
        self.update()

    def set_cues(self, cues: List[Cue]):
        self.cues = cues
        self.update()

    def set_selected(self, index: int):
        if index != self.selected:
            self.selected = index
            if 0 <= index < len(self.cues) and not self._drag:
                c = self.cues[index]
                if c.end < self.left or c.start > self.left + self.span:
                    self.left = self._clamp_left(c.start - self.span * 0.2)
            self.update()

    def set_position(self, t: float, playing: bool = False):
        self.position = t
        if not self._drag and (playing or self.follow):
            if t < self.left or t > self.left + self.span * 0.92:
                self.left = self._clamp_left(t - self.span * 0.1)
        self.update()

    # ---- geometry

    def _clamp_left(self, left: float) -> float:
        return max(0.0, min(left, max(0.0, self.duration - self.span)))

    def _x(self, t: float) -> float:
        return (t - self.left) / self.span * self.width()

    def _t(self, x: float) -> float:
        return self.left + x / max(1, self.width()) * self.span

    def _hit(self, x: float, y: float):
        """What is under the pointer: (kind, cue index)."""
        if y < self.height() - 34:
            return "seek", -1
        for i, c in enumerate(self.cues):
            a, b = self._x(c.start), self._x(c.end)
            if b < -20 or a > self.width() + 20:
                continue
            if abs(x - a) <= self.EDGE and x < (a + b) / 2:
                return "start", i
            if abs(x - b) <= self.EDGE:
                return "end", i
            if a < x < b:
                return "move", i
        return "seek", -1

    # ---- painting

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), QColor(theme.GLASS))
        wave_h = h - 38
        mid = 4 + wave_h / 2

        # ruler
        p.setFont(QFont("Consolas", 7))
        step = next(s for s in (0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600)
                    if s / self.span * w >= 56)
        t = (int(self.left / step)) * step
        while t < self.left + self.span:
            x = self._x(t)
            if x >= 0:
                p.setPen(QPen(QColor(255, 255, 255, 22)))
                p.drawLine(QPointF(x, 0), QPointF(x, h))
                p.setPen(QColor(theme.MUTED))
                m, s = divmod(t, 60)
                hh, m = divmod(int(m), 60)
                label = (f"{hh}:{m:02d}:{int(s):02d}" if hh else f"{m}:{s:04.1f}" if step < 1
                         else f"{m}:{int(s):02d}")
                p.drawText(QPointF(x + 3, 10), label)
            t += step

        # waveform
        if self.peaks:
            grad = QLinearGradient(0, 4, 0, 4 + wave_h)
            grad.setColorAt(0.0, QColor(theme.PINK))
            grad.setColorAt(0.5, QColor(theme.AMBER))
            grad.setColorAt(1.0, QColor(theme.PINK))
            n = len(self.peaks)
            top, bottom = [], []
            per_px = self.span * PEAKS_PER_SECOND / max(1, w)
            for x in range(w):
                i0 = int((self.left * PEAKS_PER_SECOND) + x * per_px)
                i1 = max(i0 + 1, int((self.left * PEAKS_PER_SECOND) + (x + 1) * per_px))
                if i0 >= n:
                    break
                v = max(self.peaks[i0:min(i1, n)]) / 255.0
                amp = max(0.6, (v ** 0.6) * (wave_h / 2 - 2))
                top.append(QPointF(x, mid - amp))
                bottom.append(QPointF(x, mid + amp))
            if top:
                p.setPen(Qt.NoPen)
                p.setBrush(grad)
                p.setOpacity(0.85)
                p.drawPolygon(QPolygonF(top + bottom[::-1]))
                p.setOpacity(1.0)
        else:
            p.setPen(QColor(theme.MUTED))
            p.setFont(QFont("Segoe UI", 8))
            text = "Reading audio…" if self._loading else ("" if self.duration else "Timeline")
            p.drawText(QRectF(0, 4, w, wave_h), Qt.AlignCenter, text)

        # caption blocks
        p.setFont(QFont("Segoe UI", 8))
        y0 = h - 30
        for i, c in enumerate(self.cues):
            a, b = self._x(c.start), self._x(c.end)
            if b < 0 or a > w:
                continue
            rect = QRectF(a, y0, max(2.0, b - a), 24)
            sel = i == self.selected
            p.setPen(QPen(QColor(theme.PINK if sel else "#6f6da8"), 1.4 if sel else 1))
            p.setBrush(QColor(255, 95, 180, 70) if sel else QColor(theme.PILL))
            p.drawRoundedRect(rect, 5, 5)
            if rect.width() > 26:
                p.setPen(QColor(theme.TEXT))
                text = " ".join(c.text.split())
                p.drawText(rect.adjusted(6, 0, -4, 0), Qt.AlignVCenter | Qt.AlignLeft,
                           p.fontMetrics().elidedText(text, Qt.ElideRight, int(rect.width() - 10)))

        # playhead
        x = self._x(self.position)
        if -1 <= x <= w + 1:
            p.setPen(QPen(QColor("#ffffff"), 1.4))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
        p.end()

    # ---- mouse

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        kind, i = self._hit(e.position().x(), e.position().y())
        t = self._t(e.position().x())
        if kind == "seek":
            self._drag = ("seek", -1, 0.0, 0.0, 0.0)
            self.seek.emit(max(0.0, min(t, self.duration or t)))
            return
        c = self.cues[i]
        self._drag = (kind, i, t - c.start, c.start, c.end)
        self.selected = i
        self.cueSelected.emit(i)
        self.update()

    def mouseMoveEvent(self, e):
        x, y = e.position().x(), e.position().y()
        if not self._drag:
            kind, _ = self._hit(x, y)
            self.setCursor(Qt.SizeHorCursor if kind in ("start", "end") else
                           Qt.OpenHandCursor if kind == "move" else Qt.ArrowCursor)
            return
        kind, i, grab, s0, e0 = self._drag
        t = self._t(x)
        if kind == "seek":
            self.seek.emit(max(0.0, min(t, self.duration or t)))
            return
        c = self.cues[i]
        lo = self.cues[i - 1].end if i > 0 else 0.0
        hi = self.cues[i + 1].start if i + 1 < len(self.cues) else (self.duration or 1e9)
        if kind == "start":
            c.start = round(max(lo, min(t, c.end - 0.1)), 3)
        elif kind == "end":
            c.end = round(min(hi, max(t, c.start + 0.1)), 3)
        else:
            length = e0 - s0
            start = max(lo, min(t - grab, hi - length))
            c.start, c.end = round(start, 3), round(start + length, 3)
        self.update()

    def mouseReleaseEvent(self, e):
        if not self._drag:
            return
        kind, i, _, s0, e0 = self._drag
        self._drag = None
        if kind != "seek" and 0 <= i < len(self.cues):
            c = self.cues[i]
            if abs(c.start - s0) > 0.0005 or abs(c.end - e0) > 0.0005:
                self.cueChanged.emit(i)
            elif kind == "move":
                self.seek.emit(c.start + 0.001)

    def wheelEvent(self, e):
        delta = e.angleDelta().y() or e.angleDelta().x()
        if not delta:
            return
        if e.modifiers() & Qt.ControlModifier:                 # zoom around the pointer
            at = self._t(e.position().x())
            frac = e.position().x() / max(1, self.width())
            self.span = max(2.0, min(self.span * (0.8 if delta > 0 else 1.25), max(4.0, self.duration or 600)))
            self.left = self._clamp_left(at - frac * self.span)
        else:
            self.left = self._clamp_left(self.left - delta / 120 * self.span * 0.15)
        self.follow = False
        self.update()
        e.accept()

    def mouseDoubleClickEvent(self, e):
        self.follow = True
