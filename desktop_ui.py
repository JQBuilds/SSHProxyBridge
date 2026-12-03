"""Rounded Qt widgets, explicit Latin/CJK font fallback and Windows backdrop."""
from __future__ import annotations

import ctypes
import os
import math

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

INK = "#272825"
MUTED = "#85877F"
TONES = {"idle": "#A3A59F", "pending": "#B88736", "good": "#278365", "bad": "#C05B53"}


def font(size=12, bold=False):
    value = QFont()
    # Latin is drawn by Times New Roman; missing CJK glyphs fall back to SimSun.
    value.setFamilies(["Times New Roman", "SimSun"])
    value.setPointSizeF(size)
    value.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    return value


def label(text="", size=12, color=INK, bold=False):
    result = QLabel(text)
    result.setFont(font(size, bold))
    result.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    return result


def icon(name, color=INK, size=24):
    pix = QPixmap(size * 2, size * 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 12, size / 12)
    p.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if name == "server":
        for y in (4, 13):
            p.drawRoundedRect(QRectF(4, y, 16, 7), 2, 2)
            p.drawPoint(QPointF(7, y + 3.5))
            p.drawLine(QPointF(12, y + 3.5), QPointF(17, y + 3.5))
    elif name in ("link", "brand"):
        p.drawLine(4, 8, 20, 8); p.drawLine(16, 4, 20, 8); p.drawLine(16, 12, 20, 8)
        p.drawLine(20, 16, 4, 16); p.drawLine(8, 12, 4, 16); p.drawLine(8, 20, 4, 16)
    elif name == "globe":
        p.drawEllipse(QRectF(3, 3, 18, 18)); p.drawEllipse(QRectF(8, 3, 8, 18))
        p.drawLine(3, 12, 21, 12)
    elif name == "plus": p.drawLine(5, 12, 19, 12); p.drawLine(12, 5, 12, 19)
    elif name == "file":
        p.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        p.drawLine(8, 9, 16, 9); p.drawLine(8, 13, 16, 13); p.drawLine(8, 17, 13, 17)
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 13), 2, 2)
        path = QPainterPath(); path.moveTo(5, 16); path.lineTo(4, 16); path.lineTo(4, 3); path.lineTo(16, 3); path.lineTo(16, 5)
        p.drawPath(path)
    elif name == "close": p.drawLine(7, 7, 17, 17); p.drawLine(17, 7, 7, 17)
    elif name == "min": p.drawLine(6, 13, 18, 13)
    elif name == "max": p.drawRoundedRect(QRectF(6, 6, 12, 12), 1, 1)
    elif name == "more":
        for x in (5, 12, 19): p.drawPoint(QPointF(x, 12))
    elif name == "arrow":
        p.setPen(QPen(QColor(color), 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(3, 12, 20, 12); p.drawLine(15, 7, 20, 12); p.drawLine(15, 17, 20, 12)
    p.end()
    pix.setDevicePixelRatio(2)
    return QIcon(pix)


class Lamp(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(20, 20)
        self.tone, self.phase = "idle", 0
        self.timer = QTimer(self)
        self.timer.setInterval(80)
        self.timer.timeout.connect(self.animate)

    def set_tone(self, tone):
        self.tone = tone
        if tone == "pending": self.timer.start()
        else: self.timer.stop()
        self.update()

    def animate(self):
        self.phase += .25
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(TONES[self.tone])
        halo = QColor(color)
        halo.setAlpha(25 if self.tone != "pending" else int(25 + 18 * (1 + math.sin(self.phase))))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo); p.drawEllipse(QRectF(2, 2, 16, 16))
        p.setBrush(color); p.drawEllipse(QRectF(6, 6, 8, 8))


class StatusNode(QFrame):
    def __init__(self, title, symbol):
        super().__init__()
        self.setObjectName("statusNode")
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 16, 20, 16)
        box.setSpacing(9)
        top = QHBoxLayout()
        glyph = QLabel(); glyph.setPixmap(icon(symbol, "#73776E").pixmap(21, 21))
        top.addWidget(glyph)
        top.addWidget(label(title, 12, bold=True))
        top.addStretch()
        self.lamp = Lamp(); top.addWidget(self.lamp)
        box.addLayout(top)
        self.address = label("—", 14)
        self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.address)
        self.status_text = label("未连接", 10.5, MUTED)
        box.addWidget(self.status_text)

    def set_status(self, status):
        self.lamp.set_tone(status.tone)
        self.status_text.setText(status.text)
        self.status_text.setStyleSheet(f"color: {TONES[status.tone]}; border: none; background: transparent;")
        self.setAccessibleName(self.address.text() + " " + status.text)


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setFixedHeight(42)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 4, 10, 4)
        from bridge import ASSET_DIR
        mark = QLabel()
        mark.setPixmap(QIcon(str(ASSET_DIR / "assets" / "bridge-mark.png")).pixmap(24, 24))
        layout.addWidget(mark)
        text = label("SSH Proxy Bridge", 11, "#777B72")
        text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(text); layout.addStretch()
        for name, action in (("min", window.showMinimized), ("max", self.toggle_max), ("close", window.close)):
            button = QPushButton()
            button.setIcon(icon(name, "#676B62", 18))
            button.setFixedSize(36, 28)
            button.setObjectName("closeWindow" if name == "close" else "windowButton")
            button.setToolTip({"min": "最小化", "max": "最大化 / 还原", "close": "隐藏到系统托盘（继续运行）"}[name])
            button.clicked.connect(action)
            layout.addWidget(button)

    def toggle_max(self):
        self.window.showNormal() if self.window.isMaximized() else self.window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window.windowHandle():
            self.window.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton: self.toggle_max()


def apply_backdrop(hwnd):
    """Ask DWM for Windows 11 desktop acrylic and native rounded corners.

    Opaque, rounded Qt surfaces remain usable if the OS rejects the request.
    """
    if os.name != "nt": return False
    try:
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        rounded = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(rounded), 4)
        light = ctypes.c_int(0)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(light), 4)
        acrylic = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW: Desktop Acrylic
        result = dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(acrylic), 4)
        if result != 0: return False
        class Margins(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]
        margins = Margins(-1, -1, -1, -1)
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(Margins)]
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        return True
    except (AttributeError, OSError):
        return False


STYLE = """
QWidget { color: #272825; }
QMainWindow { background: transparent; }
QWidget#root { background: rgba(246,247,244,230); border: 1px solid rgba(255,255,255,210); border-radius: 18px; }
QWidget#sidebar { background: rgba(232,234,230,155); border-right: 1px solid rgba(205,210,201,110); border-bottom-left-radius: 18px; }
QWidget#main, QScrollArea, QScrollArea > QWidget > QWidget { background: transparent; border: none; }
QFrame#card, QFrame#overview { background: rgba(255,255,255,200); border: 1px solid rgba(214,219,210,150); border-radius: 18px; }
QFrame#statusNode { background: transparent; border: none; }
QFrame#badge { background: rgba(255,255,255,170); border: 1px solid #E0E4DC; border-radius: 13px; }
QLineEdit, QComboBox { background: rgba(249,250,247,225); border: 1px solid #E0E3DC; border-radius: 9px; padding: 7px 11px; min-height: 22px; selection-background-color: #DCE6D6; selection-color: #20251D; }
QLineEdit:focus, QComboBox:focus { border: 1px solid #8A9980; background: #FFFFFF; }
QLineEdit:disabled, QComboBox:disabled { background: rgba(238,240,235,160); color: #94998E; border-color: #E6E9E1; }
QLineEdit::placeholder { color: #ABB0A5; }
QComboBox::drop-down { border: none; width: 26px; }
QComboBox QAbstractItemView { background: #FFFFFF; border: 1px solid #E1E4DB; padding: 5px; selection-background-color: #EDF1E8; selection-color: #252A20; outline: none; }
QPushButton { background: rgba(255,255,255,190); border: 1px solid #DDE2D7; border-radius: 10px; padding: 9px 15px; }
QPushButton:hover { background: #FFFFFF; border-color: #BCC7B2; }
QPushButton:pressed { background: #E9EEE3; }
QPushButton:focus { border-color: #87987B; }
QPushButton:disabled { color: #A4AB9C; background: rgba(230,234,223,140); border-color: transparent; }
QPushButton#primary { color: #FFFFFF; background: #30362C; border: 1px solid #30362C; }
QPushButton#primary:hover { background: #454F3D; }
QPushButton#primary:disabled { background: #DFE5D8; color: #A1AB96; border-color: transparent; }
QPushButton#ghost { background: transparent; border-color: transparent; padding: 7px 11px; }
QPushButton#ghost:hover { background: rgba(221,228,213,150); }
QPushButton#windowButton, QPushButton#closeWindow { border: none; background: transparent; border-radius: 7px; padding: 0; }
QPushButton#windowButton:hover { background: #E0E5DA; }
QPushButton#closeWindow:hover { background: #F1DBD6; }
QListWidget { background: transparent; border: none; outline: none; padding: 0; }
QListWidget::item { padding: 12px 12px; border: 1px solid transparent; border-radius: 10px; margin: 3px 0; }
QListWidget::item:hover { background: rgba(255,255,255,120); }
QListWidget::item:selected { background: rgba(255,255,255,225); border: 1px solid rgba(204,213,194,160); color: #27301F; }
QListWidget:disabled { color: #858B7C; }
QPlainTextEdit { background: rgba(255,255,255,175); color: #70786A; border: 1px solid rgba(211,220,202,150); border-radius: 12px; padding: 10px 12px; selection-background-color: #DEE9D5; }
QScrollBar:vertical { background: transparent; width: 7px; margin: 3px 0; }
QScrollBar::handle:vertical { background: #D5DCCE; border-radius: 3px; min-height: 26px; }
QScrollBar::handle:vertical:hover { background: #B7C2AD; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QMenu { background: #FCFDF9; border: 1px solid #DCE3D4; border-radius: 10px; padding: 7px; }
QMenu::item { padding: 8px 22px 8px 13px; border-radius: 6px; }
QMenu::item:selected { background: #E9EFDF; }
QMenu::item:disabled { color: #A4AC9A; }
QToolTip { background: #FCFDF9; color: #4B5742; border: 1px solid #D9E3CE; padding: 7px; }
"""
