"""Rounded Qt widgets, light/dark glass themes, live speed sparkline, and cross-platform backdrop."""
from __future__ import annotations

import ctypes
import math
import os
import sys
from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

INK = "#272825"
MUTED = "#85877F"
TONES = {"idle": "#A3A59F", "pending": "#B88736", "good": "#278365", "bad": "#C05B53"}

THEMES = {
    "light": {
        "ink": "#272825",
        "muted": "#7C8076",
        "icon": "#6E7665",
        "arrow": "#B8BFB0",
        "root_bg": "rgba(246,247,244,236)",
        "root_border": "rgba(255,255,255,215)",
        "sidebar_bg": "rgba(232,235,229,170)",
        "sidebar_border": "rgba(205,210,201,125)",
        "card_bg": "rgba(255,255,255,212)",
        "card_border": "rgba(212,218,208,165)",
        "telemetry_bg": "rgba(246,248,244,185)",
        "telemetry_border": "rgba(216,222,212,155)",
        "badge_bg": "rgba(255,255,255,185)",
        "badge_border": "#DCE2D6",
        "pill_bg": "#EEF2E8",
        "pill_fg": "#47533E",
        "pill_border": "#D7E0CE",
        "input_bg": "rgba(249,250,247,235)",
        "input_border": "#DDE2D8",
        "input_focus_bg": "#FFFFFF",
        "input_focus_border": "#84947A",
        "input_dis_bg": "rgba(238,240,235,165)",
        "input_dis_fg": "#94998E",
        "btn_bg": "rgba(255,255,255,205)",
        "btn_border": "#DCE2D6",
        "btn_hover_bg": "#FFFFFF",
        "btn_hover_border": "#B8C4AE",
        "btn_press_bg": "#E9EEE3",
        "btn_dis_bg": "rgba(230,234,223,145)",
        "btn_dis_fg": "#A4AB9C",
        "primary_bg": "#2E352A",
        "primary_fg": "#FFFFFF",
        "primary_hover": "#434D3C",
        "primary_dis_bg": "#DFE5D8",
        "primary_dis_fg": "#A1AB96",
        "ghost_hover": "rgba(221,228,213,155)",
        "nav_active_bg": "rgba(255,255,255,235)",
        "nav_active_border": "rgba(196,207,186,180)",
        "nav_active_fg": "#242D1E",
        "log_bg": "rgba(255,255,255,185)",
        "log_fg": "#5F6759",
        "menu_bg": "#FCFDF9",
        "menu_border": "#DCE3D4",
        "menu_sel": "#E9EFDF",
        "win_hover": "#E0E5DA",
        "close_hover": "#F1DBD6",
        "scroll_handle": "#D5DCCE",
        "scroll_hover": "#B7C2AD",
        "dialog_bg": "#F5F6F2",
        "spark_up": "#C48D34",
        "spark_down": "#278365",
        "spark_grid": "rgba(133,135,127,45)",
    },
    "dark": {
        "ink": "#ECEEE9",
        "muted": "#9AA095",
        "icon": "#A8B0A1",
        "arrow": "#5B6157",
        "root_bg": "rgba(28,31,28,242)",
        "root_border": "rgba(82,88,78,160)",
        "sidebar_bg": "rgba(22,25,22,215)",
        "sidebar_border": "rgba(64,70,61,150)",
        "card_bg": "rgba(38,42,38,225)",
        "card_border": "rgba(72,79,69,165)",
        "telemetry_bg": "rgba(31,35,31,210)",
        "telemetry_border": "rgba(66,73,63,165)",
        "badge_bg": "rgba(44,49,44,210)",
        "badge_border": "#485045",
        "pill_bg": "#333B31",
        "pill_fg": "#C5D4BC",
        "pill_border": "#4B5647",
        "input_bg": "rgba(30,33,30,235)",
        "input_border": "#444C41",
        "input_focus_bg": "#232723",
        "input_focus_border": "#7F9972",
        "input_dis_bg": "rgba(35,38,35,165)",
        "input_dis_fg": "#6C7368",
        "btn_bg": "rgba(48,53,47,215)",
        "btn_border": "#4D5549",
        "btn_hover_bg": "#3A4139",
        "btn_hover_border": "#6F7E68",
        "btn_press_bg": "#2B302B",
        "btn_dis_bg": "rgba(42,46,41,140)",
        "btn_dis_fg": "#676E63",
        "primary_bg": "#4F7D5E",
        "primary_fg": "#FFFFFF",
        "primary_hover": "#5F9270",
        "primary_dis_bg": "#323A33",
        "primary_dis_fg": "#677268",
        "ghost_hover": "rgba(76,86,73,130)",
        "nav_active_bg": "rgba(56,63,55,235)",
        "nav_active_border": "rgba(104,122,97,185)",
        "nav_active_fg": "#F2F5EF",
        "log_bg": "rgba(29,33,29,210)",
        "log_fg": "#B8C0B2",
        "menu_bg": "#252925",
        "menu_border": "#454D42",
        "menu_sel": "#384236",
        "win_hover": "#3A4038",
        "close_hover": "#6B3835",
        "scroll_handle": "#495246",
        "scroll_hover": "#647060",
        "dialog_bg": "#202320",
        "spark_up": "#E0A84B",
        "spark_down": "#47B58C",
        "spark_grid": "rgba(154,160,149,45)",
    },
}


def resolve_theme(mode: str = "light") -> str:
    if mode in ("light", "dark"):
        return mode
    # mode == "system"
    if sys.platform == "win32":
        try:
            import winreg
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            ) as key:
                val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
                return "dark" if int(val) == 0 else "light"
        except OSError:
            pass
    try:
        app = QApplication.instance()
        if app and app.styleHints().colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
    except Exception:
        pass
    return "light"


def font(size=12, bold=False):
    value = QFont()
    if sys.platform == "darwin":
        value.setFamilies(["SF Pro Text", "PingFang SC", "Helvetica Neue", "Songti SC"])
    elif os.name == "nt":
        # Latin is drawn by Times New Roman; missing CJK glyphs fall back to SimSun.
        value.setFamilies(["Times New Roman", "SimSun"])
    else:
        value.setFamilies(["DejaVu Sans", "Noto Sans CJK SC"])
    value.setPointSizeF(size)
    value.setWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    return value


def label(text="", size=12, color=None, bold=False, role=""):
    result = QLabel(text)
    result.setFont(font(size, bold))
    if role:
        result.setObjectName(role)
    if color:
        result.setStyleSheet(f"color: {color}; background: transparent; border: none;")
    else:
        result.setStyleSheet("background: transparent; border: none;")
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
    elif name == "plus":
        p.drawLine(5, 12, 19, 12); p.drawLine(12, 5, 12, 19)
    elif name == "file":
        p.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        p.drawLine(8, 9, 16, 9); p.drawLine(8, 13, 16, 13); p.drawLine(8, 17, 13, 17)
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 13), 2, 2)
        path = QPainterPath()
        path.moveTo(5, 16); path.lineTo(4, 16); path.lineTo(4, 3); path.lineTo(16, 3); path.lineTo(16, 5)
        p.drawPath(path)
    elif name == "settings":
        p.drawEllipse(QRectF(8.5, 8.5, 7, 7))
        for deg in range(0, 360, 45):
            rad = math.radians(deg)
            p.drawLine(
                QPointF(12 + math.cos(rad) * 6.3, 12 + math.sin(rad) * 6.3),
                QPointF(12 + math.cos(rad) * 9.0, 12 + math.sin(rad) * 9.0),
            )
    elif name == "back":
        p.drawLine(19, 12, 5, 12); p.drawLine(10, 7, 5, 12); p.drawLine(10, 17, 5, 12)
    elif name == "activity":
        path = QPainterPath()
        path.moveTo(3, 12); path.lineTo(7, 12); path.lineTo(10, 5); path.lineTo(14, 19); path.lineTo(17, 12); path.lineTo(21, 12)
        p.drawPath(path)
    elif name == "shield":
        path = QPainterPath()
        path.moveTo(12, 3); path.lineTo(19, 6); path.lineTo(19, 12)
        path.quadTo(19, 18, 12, 21); path.quadTo(5, 18, 5, 12); path.lineTo(5, 6); path.closeSubpath()
        p.drawPath(path)
    elif name == "close":
        p.drawLine(7, 7, 17, 17); p.drawLine(17, 7, 7, 17)
    elif name == "min":
        p.drawLine(6, 13, 18, 13)
    elif name == "max":
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 1, 1)
    elif name == "more":
        for x in (5, 12, 19):
            p.drawPoint(QPointF(x, 12))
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
        if tone == "pending":
            self.timer.start()
        else:
            self.timer.stop()
        self.update()

    def animate(self):
        self.phase += 0.25
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(TONES[self.tone])
        halo = QColor(color)
        halo.setAlpha(28 if self.tone != "pending" else int(28 + 20 * (1 + math.sin(self.phase))))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo); p.drawEllipse(QRectF(2, 2, 16, 16))
        p.setBrush(color); p.drawEllipse(QRectF(6, 6, 8, 8))


class SpeedSparkline(QWidget):
    """Lightweight rolling 30-second live throughput micro-chart."""

    def __init__(self, parent=None, capacity: int = 30):
        super().__init__(parent)
        self.capacity = capacity
        self.up_samples: deque[float] = deque([0.0] * capacity, maxlen=capacity)
        self.down_samples: deque[float] = deque([0.0] * capacity, maxlen=capacity)
        self.theme_name = "light"
        self.setFixedSize(128, 26)

    def set_theme(self, theme_name: str):
        self.theme_name = theme_name if theme_name in THEMES else "light"
        self.update()

    def push(self, up_bps: float, down_bps: float):
        self.up_samples.append(max(0.0, float(up_bps)))
        self.down_samples.append(max(0.0, float(down_bps)))
        self.update()

    def reset(self):
        self.up_samples = deque([0.0] * self.capacity, maxlen=self.capacity)
        self.down_samples = deque([0.0] * self.capacity, maxlen=self.capacity)
        self.update()

    def paintEvent(self, _):
        t = THEMES[self.theme_name]
        w, h = self.width(), self.height()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Baseline
        p.setPen(QPen(QColor(t["spark_grid"]), 1.0))
        p.drawLine(2, h - 3, w - 2, h - 3)

        peak = max(max(self.down_samples), max(self.up_samples), 1024.0)

        def draw_series(samples: deque[float], hex_color: str, fill_alpha: int):
            pts = []
            n = len(samples)
            for i, val in enumerate(samples):
                x = 2 + (w - 4) * (i / max(1, n - 1))
                ratio = min(1.0, val / peak)
                y = (h - 3) - ratio * (h - 7)
                pts.append(QPointF(x, y))
            if len(pts) < 2:
                return
            path = QPainterPath(pts[0])
            for pt in pts[1:]:
                path.lineTo(pt)
            fill_path = QPainterPath(path)
            fill_path.lineTo(pts[-1].x(), h - 3)
            fill_path.lineTo(pts[0].x(), h - 3)
            fill_path.closeSubpath()
            c = QColor(hex_color)
            grad = QLinearGradient(0, 2, 0, h - 3)
            c_top = QColor(c); c_top.setAlpha(fill_alpha)
            c_bot = QColor(c); c_bot.setAlpha(4)
            grad.setColorAt(0.0, c_top)
            grad.setColorAt(1.0, c_bot)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(grad)
            p.drawPath(fill_path)
            p.setPen(QPen(c, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)

        draw_series(self.down_samples, t["spark_down"], 55)
        draw_series(self.up_samples, t["spark_up"], 32)
        p.end()


class StatusNode(QFrame):
    def __init__(self, title, symbol):
        super().__init__()
        self.symbol = symbol
        self.setObjectName("statusNode")
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 12, 18, 12)
        box.setSpacing(6)
        top = QHBoxLayout()
        self.glyph = QLabel()
        self.glyph.setPixmap(icon(symbol, "#73776E").pixmap(20, 20))
        top.addWidget(self.glyph)
        self.title_label = label(title, 11.5, bold=True)
        top.addWidget(self.title_label)
        top.addStretch()
        self.lamp = Lamp()
        top.addWidget(self.lamp)
        box.addLayout(top)
        self.address = label("—", 13.5)
        self.address.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        box.addWidget(self.address)
        self.status_text = label("未连接", 10.5, role="mutedLabel")
        box.addWidget(self.status_text)

    def set_theme(self, theme_name: str):
        t = THEMES[theme_name]
        self.glyph.setPixmap(icon(self.symbol, t["icon"]).pixmap(20, 20))

    def set_status(self, status):
        self.lamp.set_tone(status.tone)
        self.status_text.setText(status.text)
        self.status_text.setStyleSheet(f"color: {TONES[status.tone]}; border: none; background: transparent;")
        self.setAccessibleName(self.address.text() + " " + status.text)


class TitleBar(QWidget):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.setFixedHeight(40)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 4, 10, 4)
        from bridge import ASSET_DIR
        mark = QLabel()
        mark.setPixmap(QIcon(str(ASSET_DIR / "assets" / "bridge-mark.png")).pixmap(22, 22))
        layout.addWidget(mark)
        self.title_text = label("SSH Proxy Bridge", 11, role="mutedLabel")
        self.title_text.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout.addWidget(self.title_text)
        layout.addStretch()
        self.win_buttons = []
        for name, action in (("min", window.showMinimized), ("max", self.toggle_max), ("close", window.close)):
            button = QPushButton()
            button.setIcon(icon(name, "#676B62", 17))
            button.setFixedSize(34, 26)
            button.setObjectName("closeWindow" if name == "close" else "windowButton")
            button.setToolTip({"min": "最小化", "max": "最大化 / 还原", "close": "隐藏到系统托盘（继续运行）"}[name])
            button.clicked.connect(action)
            layout.addWidget(button)
            self.win_buttons.append((name, button))

    def set_theme(self, theme_name: str):
        t = THEMES[theme_name]
        for name, btn in self.win_buttons:
            btn.setIcon(icon(name, t["icon"], 17))

    def toggle_max(self):
        self.window.showNormal() if self.window.isMaximized() else self.window.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.window.windowHandle():
            self.window.windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_max()


def apply_backdrop(hwnd, dark: bool = False):
    """Ask DWM for Windows 11 desktop acrylic and native rounded corners."""
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        rounded = ctypes.c_int(2)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(rounded), 4)
        dark_val = ctypes.c_int(1 if dark else 0)
        dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), 4)
        acrylic = ctypes.c_int(3)  # DWMSBT_TRANSIENTWINDOW: Desktop Acrylic
        result = dwm.DwmSetWindowAttribute(hwnd, 38, ctypes.byref(acrylic), 4)
        if result != 0:
            return False

        class Margins(ctypes.Structure):
            _fields_ = [("left", ctypes.c_int), ("right", ctypes.c_int), ("top", ctypes.c_int), ("bottom", ctypes.c_int)]

        margins = Margins(-1, -1, -1, -1)
        dwm.DwmExtendFrameIntoClientArea.argtypes = [wintypes.HWND, ctypes.POINTER(Margins)]
        dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        return True
    except (AttributeError, OSError):
        return False


def build_stylesheet(theme_name: str = "light") -> str:
    t = THEMES.get(theme_name) or THEMES["light"]
    return f"""
QWidget {{ color: {t['ink']}; }}
QMainWindow {{ background: transparent; }}
QDialog {{ background: {t['dialog_bg']}; }}
QLabel#mutedLabel {{ color: {t['muted']}; background: transparent; border: none; }}
QLabel#pill {{ background: {t['pill_bg']}; color: {t['pill_fg']}; border: 1px solid {t['pill_border']}; border-radius: 10px; padding: 3px 9px; }}
QWidget#root {{ background: {t['root_bg']}; border: 1px solid {t['root_border']}; border-radius: 18px; }}
QWidget#sidebar {{ background: {t['sidebar_bg']}; border-right: 1px solid {t['sidebar_border']}; border-bottom-left-radius: 18px; }}
QWidget#main, QScrollArea, QScrollArea > QWidget > QWidget {{ background: transparent; border: none; }}
QFrame#card, QFrame#overview {{ background: {t['card_bg']}; border: 1px solid {t['card_border']}; border-radius: 16px; }}
QFrame#telemetryBar {{ background: {t['telemetry_bg']}; border-top: 1px solid {t['telemetry_border']}; border-bottom-left-radius: 15px; border-bottom-right-radius: 15px; }}
QFrame#statusNode {{ background: transparent; border: none; }}
QFrame#badge {{ background: {t['badge_bg']}; border: 1px solid {t['badge_border']}; border-radius: 13px; }}
QLineEdit, QComboBox {{ background: {t['input_bg']}; border: 1px solid {t['input_border']}; border-radius: 9px; padding: 6px 10px; min-height: 20px; selection-background-color: {t['pill_bg']}; selection-color: {t['ink']}; }}
QLineEdit:focus, QComboBox:focus {{ border: 1px solid {t['input_focus_border']}; background: {t['input_focus_bg']}; }}
QLineEdit:disabled, QComboBox:disabled {{ background: {t['input_dis_bg']}; color: {t['input_dis_fg']}; border-color: transparent; }}
QLineEdit::placeholder {{ color: {t['muted']}; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{ background: {t['menu_bg']}; color: {t['ink']}; border: 1px solid {t['menu_border']}; padding: 4px; selection-background-color: {t['menu_sel']}; selection-color: {t['ink']}; outline: none; }}
QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox:disabled {{ color: {t['input_dis_fg']}; }}
QPushButton {{ background: {t['btn_bg']}; border: 1px solid {t['btn_border']}; border-radius: 10px; padding: 8px 14px; }}
QPushButton:hover {{ background: {t['btn_hover_bg']}; border-color: {t['btn_hover_border']}; }}
QPushButton:pressed {{ background: {t['btn_press_bg']}; }}
QPushButton:focus {{ border-color: {t['input_focus_border']}; }}
QPushButton:disabled {{ color: {t['btn_dis_fg']}; background: {t['btn_dis_bg']}; border-color: transparent; }}
QPushButton#primary {{ color: {t['primary_fg']}; background: {t['primary_bg']}; border: 1px solid {t['primary_bg']}; }}
QPushButton#primary:hover {{ background: {t['primary_hover']}; border-color: {t['primary_hover']}; }}
QPushButton#primary:disabled {{ background: {t['primary_dis_bg']}; color: {t['primary_dis_fg']}; border-color: transparent; }}
QPushButton#ghost {{ background: transparent; border-color: transparent; padding: 6px 10px; }}
QPushButton#ghost:hover {{ background: {t['ghost_hover']}; }}
QPushButton#tabButton {{ background: transparent; border: 1px solid transparent; border-radius: 10px; padding: 7px 14px; color: {t['muted']}; }}
QPushButton#tabButton:hover {{ background: {t['ghost_hover']}; color: {t['ink']}; }}
QPushButton#tabButton[active="true"] {{ background: {t['nav_active_bg']}; border: 1px solid {t['nav_active_border']}; color: {t['nav_active_fg']}; font-weight: bold; }}
QPushButton#windowButton, QPushButton#closeWindow {{ border: none; background: transparent; border-radius: 7px; padding: 0; }}
QPushButton#windowButton:hover {{ background: {t['win_hover']}; }}
QPushButton#closeWindow:hover {{ background: {t['close_hover']}; }}
QListWidget {{ background: transparent; border: none; outline: none; padding: 0; }}
QListWidget::item {{ padding: 10px 11px; border: 1px solid transparent; border-radius: 10px; margin: 2px 0; }}
QListWidget::item:hover {{ background: {t['ghost_hover']}; }}
QListWidget::item:selected {{ background: {t['nav_active_bg']}; border: 1px solid {t['nav_active_border']}; color: {t['nav_active_fg']}; }}
QListWidget:disabled {{ color: {t['input_dis_fg']}; }}
QPlainTextEdit {{ background: {t['log_bg']}; color: {t['log_fg']}; border: 1px solid {t['card_border']}; border-radius: 12px; padding: 9px 12px; selection-background-color: {t['pill_bg']}; }}
QProgressBar {{ background: {t['input_bg']}; border: 1px solid {t['input_border']}; border-radius: 6px; text-align: center; }}
QProgressBar::chunk {{ background: {t['primary_bg']}; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 7px; margin: 3px 0; }}
QScrollBar::handle:vertical {{ background: {t['scroll_handle']}; border-radius: 3px; min-height: 26px; }}
QScrollBar::handle:vertical:hover {{ background: {t['scroll_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QMenu {{ background: {t['menu_bg']}; border: 1px solid {t['menu_border']}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 7px 20px 7px 12px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t['menu_sel']}; }}
QMenu::item:disabled {{ color: {t['btn_dis_fg']}; }}
QToolTip {{ background: {t['menu_bg']}; color: {t['ink']}; border: 1px solid {t['menu_border']}; padding: 6px 8px; }}
"""


STYLE = build_stylesheet("light")
