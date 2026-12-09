"""The start-up screen: logo, what is being loaded or checked, and how far along it is."""
from __future__ import annotations

import time

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from . import theme

W, H = 600, 320


def paint(p: QPainter, version: str, status: str, percent: int, count: str = "") -> None:
    """Draw the whole screen (also used to make the still image the packaged app shows while unpacking)."""
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    box = QRectF(1, 1, W - 2, H - 2)
    bg = QLinearGradient(0, 0, W * 0.5, H)
    bg.setColorAt(0, QColor(theme.BG_TOP))
    bg.setColorAt(1, QColor(theme.BG_BOTTOM))
    p.setBrush(bg)
    p.setPen(QPen(QColor(255, 255, 255, 48), 1.5))
    p.drawRoundedRect(box, 22, 22)
    glow = QLinearGradient(0, H * 0.55, W, H)                # the app's pink-to-amber wash, bottom right
    glow.setColorAt(0, QColor(255, 95, 143, 0))
    glow.setColorAt(1, QColor(255, 95, 143, 34))
    p.setPen(Qt.NoPen)
    p.setBrush(glow)
    p.drawRoundedRect(box, 22, 22)

    theme._tile(p, QRectF(34, 44, 150, 120))
    x = 196
    big = QFont(theme.FAMILY)
    big.setPixelSize(36)
    big.setWeight(QFont.DemiBold)
    big.setLetterSpacing(QFont.AbsoluteSpacing, 1.2)
    p.setFont(big)
    fm = p.fontMetrics()
    p.setPen(QColor(theme.TEXT))
    p.drawText(QPointF(x, 104), "SI")
    x2 = x + fm.horizontalAdvance("SI ")
    name = "CAPTION STUDIO"
    grad = QLinearGradient(x2, 0, x2 + fm.horizontalAdvance(name), 0)
    grad.setColorAt(0, QColor(theme.PINK_HOT))
    grad.setColorAt(1, QColor(theme.AMBER))
    path = QPainterPath()
    path.addText(QPointF(x2, 104), big, name)
    p.fillPath(path, grad)
    small = QFont(theme.FAMILY)
    small.setPixelSize(12)
    small.setWeight(QFont.DemiBold)
    small.setLetterSpacing(QFont.AbsoluteSpacing, 3.4)
    p.setFont(small)
    p.setPen(QColor(theme.MUTED))
    p.drawText(QPointF(x + 2, 128), "BY STREAMING IDIOT")
    small.setLetterSpacing(QFont.AbsoluteSpacing, 0.5)
    p.setFont(small)
    p.drawText(QRectF(0, 114, W - 40, 20), Qt.AlignRight | Qt.AlignVCenter, "v" + version)

    # status line, percentage, bar
    left, right, bar_y = 40, W - 40, 262
    text = QFont(theme.FAMILY)
    text.setPixelSize(15)
    p.setFont(text)
    p.setPen(QColor(theme.TEXT))
    p.drawText(QRectF(left, bar_y - 40, right - left - 90, 26), Qt.AlignLeft | Qt.AlignVCenter, status)
    pct = QFont(theme.FAMILY)
    pct.setPixelSize(22)
    pct.setWeight(QFont.DemiBold)
    p.setFont(pct)
    p.setPen(QColor(theme.AMBER))
    p.drawText(QRectF(right - 90, bar_y - 44, 90, 30), Qt.AlignRight | Qt.AlignVCenter, f"{percent}%")
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 26))
    track = QRectF(left, bar_y, right - left, 10)
    p.drawRoundedRect(track, 5, 5)
    if percent > 0:
        fill = QRectF(left, bar_y, max(10.0, track.width() * min(100, percent) / 100), 10)
        g = QLinearGradient(left, 0, right, 0)
        g.setColorAt(0, QColor(theme.PINK_HOT))
        g.setColorAt(1, QColor(theme.AMBER))
        p.setBrush(g)
        p.drawRoundedRect(fill, 5, 5)
    if count:
        tiny = QFont(theme.FAMILY)
        tiny.setPixelSize(11)
        p.setFont(tiny)
        p.setPen(QColor(theme.MUTED))
        p.drawText(QRectF(left, bar_y + 16, right - left, 18), Qt.AlignLeft | Qt.AlignVCenter, count)


class Splash(QWidget):
    """Shown from the moment the program starts until the main window is ready."""

    def __init__(self, version: str, steps: int):
        super().__init__(None, Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setFixedSize(W, H)
        self.version, self.steps = version, max(1, steps)
        self.done, self.status = 0, "Starting"
        self.began = time.monotonic()
        screen = QGuiApplication.primaryScreen()
        if screen:
            g = screen.availableGeometry()
            self.move(g.center().x() - W // 2, g.center().y() - H // 2)

    @property
    def percent(self) -> int:
        return min(100, round(100 * self.done / self.steps))

    def step(self, status: str) -> None:
        """One more item is about to be loaded or checked."""
        self.status = status
        self.repaint()
        QApplication.processEvents()
        self.done = min(self.steps, self.done + 1)

    def finish(self, window: QWidget) -> None:
        self.done, self.status = self.steps, "Ready"
        self.repaint()
        QApplication.processEvents()
        wait = 0.9 - (time.monotonic() - self.began)          # long enough to be read, never a hold-up
        if wait > 0:
            time.sleep(min(wait, 0.9))
        window.show()
        self.close()

    def paintEvent(self, _):
        p = QPainter(self)
        shown = min(self.steps, self.done + (0 if self.done >= self.steps else 1))
        paint(p, self.version, self.status + ("" if self.status == "Ready" else "…"), self.percent,
              f"Loading and checking item {shown} of {self.steps}" if self.done < self.steps
              else f"All {self.steps} items loaded and checked")
        p.end()


def save_still(path: str, version: str) -> None:
    """The picture the packaged program shows while it unpacks itself, before this code can run."""
    pm = QPixmap(W, H)
    pm.fill(QColor(theme.BG_BOTTOM))          # opaque: that screen cannot blend soft corners
    p = QPainter(pm)
    paint(p, version, "Starting…", 0, "Unpacking the program")
    p.end()
    pm.save(path, "PNG")
