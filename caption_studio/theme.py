"""Application look - matches the Streaming Idiot (SI) VST plugin theme."""
import os

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QFontDatabase, QIcon, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap)
from PySide6.QtWidgets import QWidget

# Palette from SILiveRack/Source/Theme.h
BG_TOP = "#1e1c42"
BG_BOTTOM = "#121027"
PANEL_TOP = "#302e5c"
PANEL_BOTTOM = "#262450"
GLASS = "#17163a"
FIELD = "#201f45"
PILL = "#3a3868"
PILL_HOVER = "#4a4880"
EDGE = "rgba(255,255,255,0.13)"
EDGE_STRONG = "rgba(255,255,255,0.19)"
TEXT = "#eef0ff"
MUTED = "#9a9cc4"
PINK = "#ff5fb4"
PINK_HOT = "#ff5f8f"          # Flanger signature
AMBER = "#ffb23d"
CYAN = "#3fd4f2"
VIOLET = "#9b6bff"
GREEN = "#3ee08f"
RED = "#ff4d5e"

# names used by the rest of the app
BG = GLASS
PANEL = "transparent"
CARD = PANEL_BOTTOM
BORDER = EDGE
ACCENT = PINK
WARN = AMBER
BAD = RED
GOOD = GREEN

FAMILY = "Segoe UI"


def load_fonts() -> None:
    """Register Bai Jamjuree, the typeface of the SI plugins."""
    global FAMILY
    import sys
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    folder = os.path.join(base, "fonts")
    family = None
    for name in ("BaiJamjureeRegular.ttf", "BaiJamjureeSemiBold.ttf"):
        fid = QFontDatabase.addApplicationFont(os.path.join(folder, name))
        if fid >= 0 and family is None:
            fams = QFontDatabase.applicationFontFamilies(fid)
            family = fams[0] if fams else None
    if family:
        FAMILY = family


def stylesheet(check_png: str) -> str:
    primary = f"qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {PINK_HOT}, stop:1 {AMBER})"
    primary_hover = "qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #ff79a3, stop:1 #ffc266)"
    panel = f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {PANEL_TOP}, stop:1 {PANEL_BOTTOM})"
    return f"""
* {{ font-family: '{FAMILY}', 'Segoe UI'; font-size: 13px; color: {TEXT}; }}
#Root {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
         stop:0 {BG_TOP}, stop:0.55 #1b1838, stop:1 #3a1c3f); }}
QDialog, QMessageBox {{ background: {BG_TOP}; }}
QToolTip {{ background: #23214a; color: {TEXT}; border: 1px solid {EDGE_STRONG}; padding: 4px 7px; }}

#Header {{ background: transparent; border-bottom: 1px solid {EDGE}; }}
#Chip {{ background: {FIELD}; border: 1px solid {EDGE}; border-radius: 12px; padding: 2px 12px;
         color: {MUTED}; font-size: 12px; }}
#Chip[state="ok"] {{ color: {GREEN}; }}
#Chip[state="bad"] {{ color: {RED}; }}

#Side {{ background: transparent; }}
#Card {{ background: {panel}; border: 1px solid {EDGE}; border-radius: 12px; }}
#CardTitle {{ font-size: 11px; font-weight: 600; color: {MUTED}; letter-spacing: 2px; }}
#Muted {{ color: {MUTED}; font-size: 12px; }}
#FileName {{ font-weight: 600; }}
#Stat {{ color: {MUTED}; font-size: 12px; }}

QPushButton {{ background: {PILL}; border: 1px solid {EDGE}; border-radius: 14px; padding: 6px 14px; }}
QPushButton:hover {{ background: {PILL_HOVER}; border-color: {EDGE_STRONG}; }}
QPushButton:pressed {{ background: {FIELD}; }}
QPushButton:disabled {{ color: #6c6e96; background: #2c2a55; border-color: rgba(255,255,255,0.06); }}
QPushButton#Primary {{ background: {primary}; border: none; color: #2a0f2a; font-weight: 600;
                       font-size: 14px; padding: 9px 14px; border-radius: 17px; }}
QPushButton#Primary:hover {{ background: {primary_hover}; }}
QPushButton#Primary:disabled {{ background: #3a3560; color: #7d7fa8; }}
LicenseDialog QPushButton:default, RequestDialog QPushButton:default {{
    background: {primary}; border: none; color: #2a0f2a; font-weight: 600; }}
LicenseDialog QPushButton:default:hover, RequestDialog QPushButton:default:hover {{ background: {primary_hover}; }}
QPushButton#Drop {{ background: {GLASS}; border: 1px dashed rgba(255,255,255,0.25); border-radius: 12px;
                    padding: 9px 10px; color: {MUTED}; }}
QPushButton#Drop:hover {{ border-color: {PINK}; color: {TEXT}; }}
QPushButton#Tool {{ padding: 4px 12px; font-size: 12px; border-radius: 12px; }}
QPushButton#Play {{ border-radius: 16px; min-width: 32px; max-width: 32px; min-height: 32px;
                    max-height: 32px; padding: 0; font-size: 13px; background: {primary};
                    border: none; color: #2a0f2a; }}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {{
    background: {FIELD}; border: 1px solid {EDGE}; border-radius: 14px; padding: 5px 12px;
    selection-background-color: {PINK}; selection-color: #2a0f2a; }}
QPlainTextEdit {{ background: {GLASS}; border: 1px solid {EDGE_STRONG}; border-radius: 10px;
    padding: 6px 8px; selection-background-color: {PINK}; selection-color: #2a0f2a; }}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus, QPlainTextEdit:focus {{
    border-color: {PINK}; }}
QLineEdit:disabled, QPlainTextEdit:disabled {{ color: #6c6e96; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{ image: url({check_png.replace('check', 'arrow')}); width: 11px; height: 11px; }}
QComboBox QAbstractItemView {{ background: #23214a; border: 1px solid {EDGE_STRONG};
    selection-background-color: {PILL_HOVER}; outline: none; padding: 4px; }}
QSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    width: 18px; border: none; background: transparent; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{ width: 15px; height: 15px; border: 1px solid rgba(255,255,255,0.3);
                        border-radius: 5px; background: {GLASS}; }}
QCheckBox::indicator:checked {{ background: {PINK}; border-color: {PINK}; image: url({check_png}); }}
QCheckBox:disabled {{ color: #6c6e96; }}

#Screen {{ background: {GLASS}; border: 2px solid rgba(190,190,255,0.35); border-radius: 14px; }}
QTableWidget {{ background: transparent; border: none; gridline-color: transparent; outline: none;
                alternate-background-color: rgba(255,255,255,0.025); }}
QTableWidget::item {{ padding: 5px 8px; border-bottom: 1px solid rgba(255,255,255,0.05); }}
QTableWidget::item:selected {{ background: rgba(255,95,180,0.22); color: {TEXT}; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none;
    border-bottom: 1px solid {EDGE}; padding: 6px 8px; font-size: 11px; font-weight: 600; }}
QTableCornerButton::section {{ background: transparent; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {PILL_HOVER}; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #5a5894; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {PILL_HOVER}; border-radius: 3px; min-width: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollArea {{ border: none; background: transparent; }}

QSlider::groove:horizontal {{ height: 4px; background: #141332; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {primary}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 12px; height: 12px; margin: -4px 0;
                              border-radius: 6px; }}

QProgressBar {{ background: #141332; border: 1px solid {EDGE}; border-radius: 6px; height: 10px; }}
QProgressBar::chunk {{ background: {primary}; border-radius: 5px; }}
#Footer {{ background: transparent; border-top: 1px solid {EDGE}; }}
#Stage {{ background: #000000; border: none; }}
#EditorBar, #ToolBar {{ background: transparent; border: none; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 4px; }}
QSplitter::handle:vertical {{ height: 10px; }}
QDialogButtonBox QPushButton {{ min-width: 70px; }}
"""


def _tile(p: QPainter, area: QRectF, glyph: str = "CC") -> None:
    """The SI logo tile: tilted gradient square with speed streaks."""
    s = min(area.width(), area.height())
    side = s * 0.68
    cx, cy = area.center().x() + s * 0.09, area.center().y()
    tile = QRectF(cx - side / 2, cy - side / 2, side, side)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(PINK))
    for i in range(3):
        y = tile.top() + tile.height() * (0.28 + 0.22 * i)
        ln = s * (0.30 if i == 1 else 0.20)
        p.drawRoundedRect(QRectF(tile.left() - ln - s * 0.02, y - s * 0.025, ln, s * 0.05), s * 0.025, s * 0.025)
    p.save()
    p.translate(cx, cy)
    p.rotate(-7)
    p.translate(-cx, -cy)
    g = QLinearGradient(tile.topLeft(), tile.bottomRight())
    g.setColorAt(0, QColor(AMBER))
    g.setColorAt(1, QColor(PINK))
    p.setBrush(g)
    p.setPen(QPen(QColor(255, 255, 255, 60), max(1.0, s * 0.02)))
    p.drawRoundedRect(tile, s * 0.17, s * 0.17)
    f = QFont(FAMILY)
    f.setPixelSize(max(6, int(side * 0.50)))
    f.setWeight(QFont.DemiBold)
    p.setFont(f)
    p.setPen(QColor("white"))
    p.drawText(tile, Qt.AlignCenter, glyph)
    p.restore()


def app_icon() -> QIcon:
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        _tile(p, QRectF(0, 0, size, size))
        p.end()
        icon.addPixmap(pm)
    return icon


class TitleWidget(QWidget):
    """Header lock-up in the plugin style: tile, "SI <NAME>" and the byline."""

    def __init__(self, name: str, version: str):
        super().__init__()
        self.name, self.version = name.upper(), version
        self.setFixedSize(420, 52)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        h = self.height()
        _tile(p, QRectF(0, 0, h * 1.25, h))
        x = h * 1.25 + 10
        big = QFont(FAMILY)
        big.setPixelSize(24)
        big.setWeight(QFont.DemiBold)
        big.setLetterSpacing(QFont.AbsoluteSpacing, 1.0)
        p.setFont(big)
        fm = p.fontMetrics()
        base = 27
        p.setPen(QColor(TEXT))
        p.drawText(QPointF(x, base), "SI")
        x2 = x + fm.horizontalAdvance("SI ")
        w2 = fm.horizontalAdvance(self.name)
        g = QLinearGradient(x2, 0, x2 + w2, 0)
        g.setColorAt(0, QColor(PINK_HOT))
        g.setColorAt(1, QColor(AMBER))
        path = QPainterPath()
        path.addText(QPointF(x2, base), big, self.name)
        p.fillPath(path, g)
        small = QFont(FAMILY)
        small.setPixelSize(10)
        small.setWeight(QFont.DemiBold)
        p.setFont(small)
        p.setPen(QColor(MUTED))
        p.drawText(QPointF(x2 + w2 + 6, base), self.version)
        small.setLetterSpacing(QFont.AbsoluteSpacing, 3.0)
        p.setFont(small)
        p.drawText(QPointF(x, base + 15), "BY STREAMING IDIOT")
        p.end()


def write_glyphs(folder: str) -> str:
    """Create the tick and drop-down arrow images the stylesheet refers to."""
    check = os.path.join(folder, "sicaption_check.png")
    pm = QPixmap(30, 30)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#2a0f2a"), 4.6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline([QPointF(x, y) for x, y in ((7, 15.5), (12.5, 21), (23, 9.5))])
    p.end()
    pm.save(check, "PNG")

    pm = QPixmap(30, 30)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen.setColor(QColor(PINK))
    p.setPen(pen)
    p.drawPolyline([QPointF(x, y) for x, y in ((5, 10), (15, 21), (25, 10))])
    p.end()
    pm.save(check.replace("check", "arrow"), "PNG")
    return check.replace("\\", "/")
