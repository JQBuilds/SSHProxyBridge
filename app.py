"""SSH Proxy Bridge: cross-platform glass UI with Settings Center and live telemetry."""
from __future__ import annotations

import copy
import json
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import paramiko
from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QCursor, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)

from autostart import get_autostart_enabled, is_autostart_supported, set_autostart_enabled
from bridge import APP_DIR, ASSET_DIR, Bridge, Profile, ProfileStore, SYNC_COMMAND, import_ssh_config, unique_imports
from desktop_ui import (
    MUTED, THEMES, Lamp, SpeedSparkline, StatusNode, TitleBar, apply_backdrop, build_stylesheet, font, icon, label,
    resolve_theme,
)
from i18n import tr
from mirrors import RemoteMirrors
from mirrors_ui import MirrorDialog
from routing import DEFAULT_DIRECT_DOMAINS, normalize_domains
from settings_store import AppSettings, SettingsStore
from single_instance import InstanceGuard
from ui_state import connection_status
from updater import evaluate_startup_transaction
from updater_ui import UpdateDialog
from version import APP_NAME, APP_VERSION, GITHUB_REPO_SLUG, GITHUB_REPO_URL, load_build_info


def _fmt_bytes(value: float) -> str:
    if value >= 1073741824:
        return f"{value / 1073741824:.2f} GB"
    if value >= 1048576:
        return f"{value / 1048576:.1f} MB"
    return f"{value / 1024:.1f} KB"


def _fmt_rate(bps: float) -> str:
    if bps >= 1048576:
        return f"{bps / 1048576:.2f} MB/s"
    return f"{bps / 1024:.1f} KB/s"


def _fmt_duration(seconds: int) -> str:
    h, rem = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class Events(QObject):
    received = Signal(str, object)


class App(QMainWindow):
    exit_completed = Signal()

    def __init__(self, store=None, auto_probe=True, settings_store=None):
        super().__init__()
        self.store = store or ProfileStore()
        self.settings_store = settings_store or SettingsStore(self.store.directory)
        self.settings: AppSettings = self.settings_store.load()
        self.active_theme = resolve_theme(self.settings.theme)

        self.setWindowTitle(self._t("window_title"))
        self.setWindowFlags(
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinMaxButtonsHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(1040, 660)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1220, screen.width() - 60), min(840, screen.height() - 60))
        self.move(screen.center() - self.rect().center())
        self.setWindowIcon(QIcon(str(ASSET_DIR / "assets" / "bridge.ico")))

        self.events = Events(self)
        self.events.received.connect(self.receive)
        self.load_error = ""
        try:
            self.profiles = self.store.load()
        except Exception as exc:
            self.profiles, self.load_error = [], str(exc)
        self.bridge = Bridge(self.emit, self.confirm_host, self.store.directory)
        self.state, self.activity, self.error = "disconnected", "", ""
        self.busy, self.closing = False, False
        self.mirror_dialog = None
        self.tray = None
        self._tray_notified = False
        self._restore_maximized = False
        self._exit_finished = False
        self.profile_id, self.local_state = "", "unknown"
        self.probe_running = False
        self.probe_generation = 0
        self.auto_probe = auto_probe
        self.glass_available = False
        self.fields, self.edit_buttons = {}, []
        self._prev_bytes_up = 0
        self._prev_bytes_down = 0
        self._last_tick_ts = time.monotonic()
        self._last_up_bps = 0.0
        self._last_down_bps = 0.0
        self._flow_arrows: list[QLabel] = []
        self._icon_buttons: list[tuple[QPushButton, str, int]] = []
        self._field_labels: dict[str, QLabel] = {}

        self._build()
        self._apply_theme(self.settings.theme, reapply_backdrop=False)
        self._apply_language()
        self.fill(self.profiles[0] if self.profiles else Profile())
        self.refresh_list()
        self._buttons()
        self.log("就绪" if self.settings.language == "zh_CN" else "Ready")

        self.tick_timer = QTimer(self)
        self.tick_timer.timeout.connect(self.tick)
        self.tick_timer.start(1000)
        self.probe_timer = QTimer(self)
        self.probe_timer.timeout.connect(self.probe_local)
        if auto_probe:
            self.probe_timer.start(7000)
            QTimer.singleShot(400, self.probe_local)
        self.probe_debounce = QTimer(self)
        self.probe_debounce.setSingleShot(True)
        self.probe_debounce.timeout.connect(self.probe_local)
        for key in ("proxy_host", "proxy_port"):
            self.fields[key].textChanged.connect(self.proxy_changed)
        for key in ("host", "remote_port", "proxy_host", "proxy_port"):
            self.fields[key].textChanged.connect(self.update_route)
        if self.load_error:
            QTimer.singleShot(300, lambda: self.alert("读取配置失败", self.load_error))
        self._build_tray()
        self._check_update_transaction()

        # Shortcut Ctrl+, (Cmd+, on macOS) opens Settings Center
        settings_sc = QShortcut(QKeySequence("Ctrl+,"), self)
        settings_sc.activated.connect(lambda: self.open_settings(0))

    def _t(self, key: str, **kwargs) -> str:
        return tr(self.settings.language, key, **kwargs)

    def _check_update_transaction(self):
        tx = evaluate_startup_transaction(self.store.directory, APP_VERSION)
        if not tx:
            return
        if tx.get("status") == "completed":
            self.log(f"版本更新完成：v{tx.get('fromVersion', '?')} -> v{tx.get('toVersion', APP_VERSION)}")
        elif tx.get("status") == "failed":
            self.log(f"上次更新未完成：{tx.get('failureReason', '')}")

    def _build_tray(self):
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray_menu = QMenu(self)
        self.tray_show_action = self.tray_menu.addAction(self._t("tray_show"), self.restore_from_tray)
        self.tray_status_action = self.tray_menu.addAction(self._t("status_disconnected"))
        self.tray_status_action.setEnabled(False)
        self.tray_menu.addSeparator()
        self.tray_settings_action = self.tray_menu.addAction(self._t("tray_settings"), lambda: self.open_settings(0))
        self.tray_update_action = self.tray_menu.addAction(self._t("tray_update", ver=APP_VERSION), self.show_updates)
        self.tray_menu.addSeparator()
        self.tray_exit_action = self.tray_menu.addAction(self._t("tray_exit"), self.request_exit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.messageClicked.connect(self.restore_from_tray)
        self.tray.show()
        self.update_tray()

    def update_tray(self):
        if not self.tray:
            return
        status_map = {
            "disconnected": self._t("status_disconnected"),
            "connected": self._t("status_connected"),
            "enabled": self._t("status_enabled"),
            "reconnecting": self._t("status_reconnecting"),
        }
        status = self._t("status_closing") if self.closing else status_map.get(self.state, self.state)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}\n{status}")
        self.tray_status_action.setText(status)
        self.tray_exit_action.setEnabled(not self.closing)

    def tray_available(self):
        return bool(self.tray and self.tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable())

    def notify_tray(self, title, message):
        if self.tray_available() and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 4000)

    def hide_to_tray(self, silent: bool = False):
        if self.tray_available():
            if self.isVisible():
                self._restore_maximized = self.isMaximized()
            self.hide()
            if not silent and not self._tray_notified:
                self._tray_notified = True
                self.notify_tray("软件继续在后台运行", "窗口已隐藏，已有连接继续运行。点击此图标显示窗口，右键菜单可退出软件。")
            if not silent:
                self.log("窗口已隐藏到右下角系统托盘；已有连接继续运行。")
        else:
            self.showMinimized()
            if not silent:
                self.log("系统托盘暂不可用，已最小化并继续运行；退出请使用更多菜单。")

    def restore_from_tray(self):
        if self._restore_maximized:
            self.showMaximized()
        else:
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.mirror_dialog:
            self.mirror_dialog.raise_()
            self.mirror_dialog.activateWindow()

    def tray_activated(self, reason):
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.restore_from_tray()

    def request_exit(self):
        if self.closing:
            return
        self.closing = True
        self.bridge.stop.set()
        self.fields["secret"].clear()
        self._buttons()
        if self.mirror_dialog:
            self.log("正在等待镜像源操作完成，然后关闭代理并退出…")
            self.mirror_dialog.request_close_when_idle()
            return
        if self.busy:
            self.log("正在等待当前操作完成，然后关闭代理并退出…")
            return
        self.close()

    def _build(self):
        self.root = QWidget()
        self.root.setObjectName("root")
        self.setCentralWidget(self.root)
        outer = QVBoxLayout(self.root)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)
        self.title_bar = TitleBar(self)
        outer.addWidget(self.title_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)

        # ---- Sidebar ----
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(220)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(18, 20, 18, 18)
        side.setSpacing(8)
        brand_row = QHBoxLayout()
        brand_row.addWidget(label("Proxy Bridge", 20, bold=True))
        brand_row.addStretch()
        self.sidebar_ver_pill = label(f"v{APP_VERSION}", 9.5, role="pill")
        brand_row.addWidget(self.sidebar_ver_pill)
        side.addLayout(brand_row)
        side.addSpacing(16)

        row = QHBoxLayout()
        self.servers_heading = label("", 11, role="mutedLabel")
        row.addWidget(self.servers_heading)
        row.addStretch()
        self.profile_count = label("0", 11, role="mutedLabel")
        row.addWidget(self.profile_count)
        side.addLayout(row)

        self.profile_list = QListWidget()
        self.profile_list.setFont(font(12.5))
        self.profile_list.currentRowChanged.connect(self.select_profile)
        side.addWidget(self.profile_list, 1)

        self.new_profile_button = self.button("", self.new_profile, "ghost", "plus")
        self.import_profile_button = self.button("", self.import_profiles, "ghost", "file")
        for btn in (self.new_profile_button, self.import_profile_button):
            btn.setStyleSheet("text-align: left; padding: 9px 11px;")
            side.addWidget(btn)
            self.edit_buttons.append(btn)

        self.delete_button = self.button("", self.delete_profile, "ghost")
        self.delete_button.setStyleSheet("text-align: left; padding: 9px 11px;")
        self.delete_button.setToolTip("删除左侧选中的本地配置，不修改服务器上的文件")
        side.addWidget(self.delete_button)

        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("color: rgba(133,135,127,60); background: rgba(133,135,127,45); max-height: 1px; border: none;")
        side.addSpacing(4)
        side.addWidget(sep)
        side.addSpacing(4)

        self.settings_button = self.button("", self.toggle_settings_view, "tabButton", "settings")
        self.settings_button.setStyleSheet("text-align: left; padding: 10px 12px;")
        self.settings_button.setToolTip("打开设置中心（开机自启、语言、主题、代理策略与镜像源管理）")
        side.addWidget(self.settings_button)
        body.addWidget(sidebar)

        # ---- Main Stacked Area (Dashboard vs Settings Center) ----
        self.pages = QStackedWidget()
        self.pages.setObjectName("main")
        body.addWidget(self.pages, 1)

        self.dashboard_page = self._build_dashboard_page()
        self.settings_page = self._build_settings_page()
        self.pages.addWidget(self.dashboard_page)
        self.pages.addWidget(self.settings_page)
        self.pages.setCurrentIndex(0)

    def _build_dashboard_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("main")
        self.main_layout = QVBoxLayout(page)
        self.main_layout.setContentsMargins(24, 16, 24, 16)
        self.main_layout.setSpacing(13)

        # Header
        head = QHBoxLayout()
        self.dashboard_title = label("", 23, bold=True)
        head.addWidget(self.dashboard_title)
        head.addStretch()
        self.badge = QFrame()
        self.badge.setObjectName("badge")
        badge_layout = QHBoxLayout(self.badge)
        badge_layout.setContentsMargins(10, 4, 13, 4)
        badge_layout.setSpacing(4)
        self.badge_lamp = Lamp()
        self.badge_text = label("", 11)
        badge_layout.addWidget(self.badge_lamp)
        badge_layout.addWidget(self.badge_text)
        head.addWidget(self.badge)
        self.help_button = self.button("", self.show_help, "ghost")
        self.help_button.setToolTip("查看首次使用、终端同步与断线恢复说明")
        head.addWidget(self.help_button)
        self.update_button = self.button("", self.show_updates, "ghost")
        self.update_button.setToolTip("检查 GitHub Releases 新版本、校验完整性与历史版本回滚")
        head.addWidget(self.update_button)
        self.main_layout.addLayout(head)

        # Upgraded Status Overview Card + Live Speed Telemetry Strip
        overview = QFrame()
        overview.setObjectName("overview")
        ov_layout = QVBoxLayout(overview)
        ov_layout.setContentsMargins(0, 0, 0, 0)
        ov_layout.setSpacing(0)

        flow = QHBoxLayout()
        flow.setContentsMargins(6, 2, 6, 2)
        flow.setSpacing(0)
        self.server_node = StatusNode("远程服务器", "server")
        self.tunnel_node = StatusNode("反向隧道", "link")
        self.proxy_node = StatusNode("本机代理", "globe")
        for i, node in enumerate((self.server_node, self.tunnel_node, self.proxy_node)):
            if i:
                arrow = QLabel()
                arrow.setPixmap(icon("arrow", "#B8BFB0").pixmap(22, 22))
                self._flow_arrows.append(arrow)
                flow.addWidget(arrow)
            flow.addWidget(node, 1)
        self.server_node.setToolTip("来自本工具建立的 SSH 连接状态")
        self.tunnel_node.setToolTip("服务器回环端口的 SSH 反向转发状态")
        self.proxy_node.setToolTip("每 7 秒检查本机 TCP 端口；外网出口请使用“测试外网”验证")
        ov_layout.addLayout(flow)

        # Live Telemetry Strip inside overview
        telemetry = QFrame()
        telemetry.setObjectName("telemetryBar")
        t_row = QHBoxLayout(telemetry)
        t_row.setContentsMargins(16, 6, 16, 6)
        t_row.setSpacing(14)

        self.mode_pill = label("", 10, role="pill")
        t_row.addWidget(self.mode_pill)

        self.speed_up_label = label("↑ 0.0 KB/s", 10.5, bold=True)
        self.speed_down_label = label("↓ 0.0 KB/s", 10.5, bold=True)
        t_row.addWidget(self.speed_up_label)
        t_row.addWidget(self.speed_down_label)

        self.sparkline = SpeedSparkline()
        self.sparkline.setToolTip("最近 30 秒实时转发速率波形（绿：下行，金：上行）")
        t_row.addWidget(self.sparkline)

        t_row.addStretch()

        self.streams_label = label("", 10, role="mutedLabel")
        self.total_traffic_label = label("", 10, role="mutedLabel")
        self.uptime_label = label("", 10, role="mutedLabel")
        for lbl in (self.streams_label, self.total_traffic_label, self.uptime_label):
            t_row.addWidget(lbl)
        ov_layout.addWidget(telemetry)
        self.main_layout.addWidget(overview)

        # Balanced Two-Card Forms (Zero clipping!)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form_body = QWidget()
        self.form_scroll.setWidget(form_body)
        forms = QHBoxLayout(form_body)
        forms.setContentsMargins(0, 0, 0, 0)
        forms.setSpacing(14)

        ssh, left, self.ssh_card_title = self.card("服务器连接")
        proxy, right, self.proxy_card_title = self.card("代理设置")
        forms.addWidget(ssh, 3)
        forms.addWidget(proxy, 2)
        self.main_layout.addWidget(self.form_scroll, 1)

        self.save_button = self.button("", self.save_profile, "ghost")
        left.itemAt(0).layout().addWidget(self.save_button)
        self.edit_buttons.append(self.save_button)

        grid = QGridLayout()
        grid.setHorizontalSpacing(11)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        left.addLayout(grid)
        grid.addWidget(self.field("配置名称", "name"), 0, 0)
        grid.addWidget(self.field("SSH 用户名", "username"), 0, 1)

        address_row = QWidget()
        ar = QHBoxLayout(address_row)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.setSpacing(10)
        ar.addWidget(self.field("服务器地址", "host", "IP / 域名"), 1)
        port_field = self.field("SSH 端口", "port")
        port_field.setFixedWidth(88)
        ar.addWidget(port_field)
        grid.addWidget(address_row, 1, 0, 1, 2)

        auth_field = QWidget()
        al = QVBoxLayout(auth_field)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(5)
        self.auth_label = label("登录方式", 10.5, role="mutedLabel")
        al.addWidget(self.auth_label)
        self.auth_box = QComboBox()
        self.auth_box.addItems(["密码登录", "SSH 密钥 / Agent"])
        self.auth_box.setFont(font(11.5))
        self.auth_box.currentTextChanged.connect(self.auth_change)
        self.fields["auth"] = self.auth_box
        al.addWidget(self.auth_box)
        grid.addWidget(auth_field, 2, 0)

        secret = self.field("登录密码", "secret", "仅本次使用")
        self.fields["secret"].setEchoMode(QLineEdit.EchoMode.Password)
        self.secret_label = secret.layout().itemAt(0).widget()
        self.fields["secret"].setToolTip("密码与密钥口令不会保存到磁盘")
        grid.addWidget(secret, 2, 1)

        self.key_row = QWidget()
        kr = QHBoxLayout(self.key_row)
        kr.setContentsMargins(0, 0, 0, 0)
        kr.setSpacing(8)
        kr.addWidget(self.field("私钥文件", "key_path", "留空使用 Agent / 默认密钥"), 1)
        self.key_button = self.button("浏览", self.browse_key, "ghost")
        kr.addWidget(self.key_button, alignment=Qt.AlignmentFlag.AlignBottom)
        self.edit_buttons.append(self.key_button)
        grid.addWidget(self.key_row, 3, 0, 1, 2)
        left.addStretch()

        # Right card: Clean Proxy Settings (Checkboxes moved to Settings Center!)
        right.addWidget(self.field("本机代理地址", "proxy_host"))
        ports = QHBoxLayout()
        ports.setSpacing(10)
        ports.addWidget(self.field("HTTP / Mixed 端口", "proxy_port"), 1)
        ports.addWidget(self.field("服务器代理端口", "remote_port"), 1)
        self.fields["proxy_port"].setToolTip("填写代理软件的 HTTP 或 Mixed 端口；暂不支持纯 SOCKS 端口")
        self.fields["remote_port"].setToolTip("在服务器上监听的固定回环端口，与 VS Code 的 Ports 面板独立")
        right.addLayout(ports)

        # Compact active policy summary bar linking straight to Settings -> Proxy tab
        policy_box = QVBoxLayout()
        policy_box.setSpacing(6)
        policy_head = QHBoxLayout()
        self.policy_summary_heading = label("", 10.5, role="mutedLabel")
        policy_head.addWidget(self.policy_summary_heading)
        policy_head.addStretch()
        self.policy_config_button = self.button("", lambda: self.open_settings(1), "ghost", "settings")
        policy_head.addWidget(self.policy_config_button)
        policy_box.addLayout(policy_head)

        self.policy_pills_row = QHBoxLayout()
        self.policy_pills_row.setSpacing(6)
        self.policy_pill_routing = label("", 9.5, role="pill")
        self.policy_pill_relay = label("", 9.5, role="pill")
        self.policy_pill_vscode = label("", 9.5, role="pill")
        self.policy_pill_empty = label("", 9.5, role="mutedLabel")
        for pill in (
            self.policy_pill_routing,
            self.policy_pill_relay,
            self.policy_pill_vscode,
            self.policy_pill_empty,
        ):
            self.policy_pills_row.addWidget(pill)
        self.policy_pills_row.addStretch()
        policy_box.addLayout(self.policy_pills_row)
        right.addLayout(policy_box)

        right.addStretch()
        proxy_bottom = QHBoxLayout()
        self.local_test = self.button("", lambda: self.probe_local(manual=True), "ghost", "globe")
        proxy_bottom.addWidget(self.local_test)
        proxy_bottom.addStretch()
        self.lease_label = label("", 10.5, role="mutedLabel")
        self.lease_label.setToolTip("异常断线后租约最长 45 秒到期；已同步 Bash 终端在下一次提示符时恢复原设置")
        proxy_bottom.addWidget(self.lease_label)
        right.addLayout(proxy_bottom)

        # Primary Action Row
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.connect_button = self.button("", self.connect_server, "primary")
        self.enable_button = self.button("", lambda: self.work(self.bridge.enable, "正在开启代理…", "enable"), "primary")
        self.disable_button = self.button("", lambda: self.work(self.bridge.disable, "正在恢复直连…", "disable"))
        self.disconnect_button = self.button("", lambda: self.work(self.bridge.disconnect, "正在断开…", "disconnect"), "ghost")
        for b in (self.connect_button, self.enable_button, self.disable_button):
            actions.addWidget(b)
        actions.addStretch()
        self.sync_button = self.button("", self.copy_sync, "ghost", "copy")
        self.sync_button.setToolTip("首次开启后，在已有远程 Bash 终端执行一次；之后每次切换先按一次 Enter")
        actions.addWidget(self.sync_button)
        actions.addWidget(self.disconnect_button)
        self.main_layout.addLayout(actions)

        # Activity Log Panel
        log_header = QHBoxLayout()
        self.log_heading = label("", 12, bold=True)
        log_header.addWidget(self.log_heading)
        log_header.addStretch()
        self.traffic = label("", 10, role="mutedLabel")
        log_header.addWidget(self.traffic)
        self.test_button = self.button("", lambda: self.work(self.bridge.test_proxy, "正在测试外网…", "test"), "ghost")
        log_header.addWidget(self.test_button)
        more = self.button("", None, "ghost", "more")
        more.setFixedWidth(36)
        more.setToolTip("更多操作")
        self.more_menu = QMenu(self)
        self.delete_action = self.more_menu.addAction("", self.delete_profile)
        self.uninstall_action = self.more_menu.addAction("", self.uninstall)
        self.more_menu.addSeparator()
        self.clear_log_action = self.more_menu.addAction("", lambda: self.log_text.clear())
        self.more_settings_action = self.more_menu.addAction("", lambda: self.open_settings(0))
        self.more_updates_action = self.more_menu.addAction("", self.show_updates)
        self.more_menu.addSeparator()
        self.exit_action = self.more_menu.addAction("", self.request_exit)
        more.clicked.connect(lambda: self.more_menu.exec(more.mapToGlobal(QPoint(0, more.height()))))
        log_header.addWidget(more)
        self.main_layout.addLayout(log_header)

        self.log_text = QPlainTextEdit()
        self.log_text.setFont(font(10.5))
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(350)
        self.log_text.setMinimumHeight(74)
        self.log_text.setMaximumHeight(124)
        self.main_layout.addWidget(self.log_text)
        return page

    def _build_settings_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("main")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)

        # Settings header
        head = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        self.settings_title_label = label("", 22, bold=True)
        self.settings_subtitle_label = label("", 10.5, role="mutedLabel")
        title_col.addWidget(self.settings_title_label)
        title_col.addWidget(self.settings_subtitle_label)
        head.addLayout(title_col)
        head.addStretch()
        self.back_dashboard_button = self.button("", self.show_dashboard, "ghost", "back")
        head.addWidget(self.back_dashboard_button)
        layout.addLayout(head)

        # Pill Tab Bar
        tab_bar = QHBoxLayout()
        tab_bar.setSpacing(6)
        self.settings_tab_buttons: list[QPushButton] = []
        for idx in range(4):
            btn = self.button("", lambda _checked=False, i=idx: self._select_settings_tab(i), "tabButton")
            tab_bar.addWidget(btn)
            self.settings_tab_buttons.append(btn)
        tab_bar.addStretch()
        layout.addLayout(tab_bar)

        self.settings_stack = QStackedWidget()
        layout.addWidget(self.settings_stack, 1)

        # ---- Tab 0: General & Appearance ----
        tab_gen = QWidget()
        gen_lay = QVBoxLayout(tab_gen)
        gen_lay.setContentsMargins(0, 4, 0, 0)
        gen_lay.setSpacing(14)

        startup_card, startup_lay, self.sec_startup_title = self.card("启动与后台")
        self.autostart_box = QCheckBox("")
        self.autostart_box.setFont(font(11.5))
        real_autostart = self.settings.auto_start
        if self.store.directory == APP_DIR and is_autostart_supported():
            real_autostart = get_autostart_enabled()
            self.settings.auto_start = real_autostart
        self.autostart_box.setChecked(real_autostart)
        self.autostart_box.setEnabled(is_autostart_supported())
        self.autostart_box.toggled.connect(self._on_autostart_toggled)
        startup_lay.addWidget(self.autostart_box)
        self.autostart_hint_label = label("", 10, role="mutedLabel")
        self.autostart_hint_label.setWordWrap(True)
        startup_lay.addWidget(self.autostart_hint_label)
        gen_lay.addWidget(startup_card)

        look_card, look_lay, self.sec_look_title = self.card("语言与主题")
        look_grid = QGridLayout()
        look_grid.setHorizontalSpacing(18)
        look_grid.setVerticalSpacing(12)
        look_grid.setColumnStretch(1, 1)
        self.lbl_language = label("", 11.5)
        self.language_box = QComboBox()
        self.language_box.setFont(font(11.5))
        self.language_box.addItem("简体中文", "zh_CN")
        self.language_box.addItem("English", "en_US")
        self.language_box.setCurrentIndex(0 if self.settings.language == "zh_CN" else 1)
        self.language_box.currentIndexChanged.connect(self._on_language_changed)
        look_grid.addWidget(self.lbl_language, 0, 0)
        look_grid.addWidget(self.language_box, 0, 1)

        self.lbl_theme = label("", 11.5)
        self.theme_box = QComboBox()
        self.theme_box.setFont(font(11.5))
        self.theme_box.addItem("", "light")
        self.theme_box.addItem("", "dark")
        self.theme_box.addItem("", "system")
        theme_idx = {"light": 0, "dark": 1, "system": 2}.get(self.settings.theme, 0)
        self.theme_box.setCurrentIndex(theme_idx)
        self.theme_box.currentIndexChanged.connect(self._on_theme_changed)
        look_grid.addWidget(self.lbl_theme, 1, 0)
        look_grid.addWidget(self.theme_box, 1, 1)
        look_lay.addLayout(look_grid)
        gen_lay.addWidget(look_card)
        gen_lay.addStretch()
        self.settings_stack.addWidget(tab_gen)

        # ---- Tab 1: Proxy & Editor Integrations ----
        tab_proxy = QWidget()
        pr_lay = QVBoxLayout(tab_proxy)
        pr_lay.setContentsMargins(0, 4, 0, 0)
        pr_lay.setSpacing(14)

        proxy_card, pc_lay, self.sec_proxy_title = self.card("当前服务器代理策略")
        self.settings_save_button = self.button("", self.save_profile, "primary")
        pc_lay.itemAt(0).layout().addWidget(self.settings_save_button)
        self.edit_buttons.append(self.settings_save_button)

        self.proxy_opts_note_label = label("", 10.5, role="mutedLabel")
        self.proxy_opts_note_label.setWordWrap(True)
        pc_lay.addWidget(self.proxy_opts_note_label)

        routing_row = QHBoxLayout()
        self.routing_box = QCheckBox("国内镜像直连")
        self.routing_box.setFont(font(11.5))
        self.routing_box.setToolTip("按直连域名名单自动分流；其他地址继续使用代理。对之后启动且支持 NO_PROXY 的程序生效。")
        self.routing_box.toggled.connect(self._refresh_policy_summary)
        routing_row.addWidget(self.routing_box)
        routing_row.addStretch()
        self.routing_button = self.button("分流规则", self.edit_routing, "ghost")
        routing_row.addWidget(self.routing_button)
        self.edit_buttons.append(self.routing_button)
        pc_lay.addLayout(routing_row)

        self.relay_box = QCheckBox("固定代理入口（常驻进程免重启）")
        self.relay_box.setFont(font(11.5))
        self.relay_box.setToolTip(
            "在服务器部署轻量级回环动态中继，对外保持固定代理端口，断线重连或更换隧道端口后 "
            "Antigravity / VS Code / Codex 等常驻进程无需重启，彻底避免端口漂移导致的 connection refused / HTTP 502。"
        )
        self.relay_box.toggled.connect(self._refresh_policy_summary)
        pc_lay.addWidget(self.relay_box)

        self.vscode_box = QCheckBox("同时配置 VS Code / Codex")
        self.vscode_box.setFont(font(11.5))
        self.vscode_box.setToolTip("开启代理时配置远程 VS Code（存在 Antigravity Remote 时同步配置）；恢复直连或正常退出时还原，保留原设置与注释。")
        self.vscode_box.toggled.connect(self._refresh_policy_summary)
        pc_lay.addWidget(self.vscode_box)

        self.vscode_hint_label = label("", 10, role="mutedLabel")
        self.vscode_hint_label.setWordWrap(True)
        pc_lay.addWidget(self.vscode_hint_label)
        pr_lay.addWidget(proxy_card)
        pr_lay.addStretch()
        self.settings_stack.addWidget(tab_proxy)

        # ---- Tab 2: Mirror Manager ----
        tab_mirrors = QWidget()
        mir_lay = QVBoxLayout(tab_mirrors)
        mir_lay.setContentsMargins(0, 4, 0, 0)
        mir_lay.setSpacing(14)

        mir_card, mc_lay, self.sec_mirrors_title = self.card("远程镜像源管理")
        self.mirrors_desc_label = label("", 11, role="mutedLabel")
        self.mirrors_desc_label.setWordWrap(True)
        mc_lay.addWidget(self.mirrors_desc_label)

        self.mirrors_status_label = label("", 11, bold=True)
        self.mirrors_status_label.setWordWrap(True)
        mc_lay.addWidget(self.mirrors_status_label)

        mir_btn_row = QHBoxLayout()
        self.mirrors_button = self.button("镜像源管理", self.show_mirrors, "primary", "globe")
        self.mirrors_button.setToolTip("连接服务器后，检查环境、镜像源和代理分流，预览并备份用户级源配置")
        mir_btn_row.addWidget(self.mirrors_button)
        mir_btn_row.addStretch()
        mc_lay.addLayout(mir_btn_row)
        mir_lay.addWidget(mir_card)
        mir_lay.addStretch()
        self.settings_stack.addWidget(tab_mirrors)

        # ---- Tab 3: About & Updates ----
        tab_about = QWidget()
        ab_lay = QVBoxLayout(tab_about)
        ab_lay.setContentsMargins(0, 4, 0, 0)
        ab_lay.setSpacing(14)

        about_card, ac_lay, self.sec_about_title = self.card("关于 SSH Proxy Bridge")
        info = load_build_info()
        meta_parts = [f"v{APP_VERSION}", GITHUB_REPO_SLUG]
        if info.get("gitCommit"):
            meta_parts.append(info["gitCommit"])
        if info.get("buildDate"):
            meta_parts.append(info["buildDate"])
        ac_lay.addWidget(label("  ·  ".join(meta_parts), 11, role="mutedLabel"))
        self.about_desc_label = label("", 11)
        self.about_desc_label.setWordWrap(True)
        ac_lay.addWidget(self.about_desc_label)

        ab_btn_row = QHBoxLayout()
        self.about_updater_button = self.button("", self.show_updates, "primary")
        self.about_github_button = self.button("", lambda: webbrowser.open(GITHUB_REPO_URL), "ghost", "globe")
        ab_btn_row.addWidget(self.about_updater_button)
        ab_btn_row.addWidget(self.about_github_button)
        ab_btn_row.addStretch()
        ac_lay.addLayout(ab_btn_row)
        ab_lay.addWidget(about_card)
        ab_lay.addStretch()
        self.settings_stack.addWidget(tab_about)

        self._select_settings_tab(0)
        return page

    def _select_settings_tab(self, index: int):
        self.settings_stack.setCurrentIndex(index)
        for i, btn in enumerate(self.settings_tab_buttons):
            btn.setProperty("active", "true" if i == index else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def open_settings(self, tab_index: int = 0):
        if not self.isVisible():
            self.restore_from_tray()
        self.pages.setCurrentIndex(1)
        self._select_settings_tab(tab_index)
        self.settings_button.setProperty("active", "true")
        self.settings_button.style().unpolish(self.settings_button)
        self.settings_button.style().polish(self.settings_button)

    def show_dashboard(self):
        self.pages.setCurrentIndex(0)
        self.settings_button.setProperty("active", "false")
        self.settings_button.style().unpolish(self.settings_button)
        self.settings_button.style().polish(self.settings_button)

    def toggle_settings_view(self):
        if self.pages.currentIndex() == 1:
            self.show_dashboard()
        else:
            self.open_settings(0)

    def _on_autostart_toggled(self, checked: bool):
        try:
            # Avoid modifying the host OS registry when tests inject an isolated store directory.
            if self.store.directory == APP_DIR:
                set_autostart_enabled(checked)
            self.settings.auto_start = checked
            self.settings_store.save(self.settings)
            self.log(("已开启开机自启（后台托盘启动）" if checked else "已关闭开机自启")
                     if self.settings.language == "zh_CN"
                     else ("Auto-start on login enabled" if checked else "Auto-start on login disabled"))
        except Exception as exc:
            self.autostart_box.blockSignals(True)
            self.autostart_box.setChecked(not checked)
            self.autostart_box.blockSignals(False)
            self.alert("开机自启设置失败", str(exc))

    def _on_language_changed(self, _index: int):
        lang = str(self.language_box.currentData() or "zh_CN")
        if lang == self.settings.language:
            return
        self.settings.language = lang
        self.settings_store.save(self.settings)
        self._apply_language()
        self.render_status()
        self.update_route()
        self.tick()
        self.update_tray()

    def _on_theme_changed(self, _index: int):
        mode = str(self.theme_box.currentData() or "light")
        self.settings.theme = mode
        self.settings_store.save(self.settings)
        self._apply_theme(mode, reapply_backdrop=True)

    def _apply_theme(self, mode: str, reapply_backdrop: bool = True):
        resolved = resolve_theme(mode)
        self.active_theme = resolved
        t = THEMES[resolved]
        self.setStyleSheet(build_stylesheet(resolved))
        self.title_bar.set_theme(resolved)
        for node in (self.server_node, self.tunnel_node, self.proxy_node):
            node.set_theme(resolved)
        for arrow in self._flow_arrows:
            arrow.setPixmap(icon("arrow", t["arrow"]).pixmap(22, 22))
        for btn, sym, sz in self._icon_buttons:
            btn.setIcon(icon(sym, t["icon"], sz))
        self.sparkline.set_theme(resolved)
        self.speed_up_label.setStyleSheet(f"color: {t['spark_up']}; background: transparent; border: none;")
        self.speed_down_label.setStyleSheet(f"color: {t['spark_down']}; background: transparent; border: none;")
        if reapply_backdrop and self.isVisible():
            self.glass_available = apply_backdrop(int(self.winId()), dark=(resolved == "dark"))

    def _apply_language(self):
        self.setWindowTitle(self._t("window_title"))
        self.servers_heading.setText(self._t("sidebar_servers"))
        self.new_profile_button.setText(self._t("btn_new_profile"))
        self.import_profile_button.setText(self._t("btn_import_profile"))
        self.delete_button.setText(self._t("btn_delete_profile"))
        self.settings_button.setText(self._t("btn_settings"))
        self.dashboard_title.setText(self._t("nav_dashboard"))
        self.help_button.setText(self._t("btn_help"))
        self.update_button.setText(self._t("btn_update", ver=APP_VERSION))
        self.server_node.title_label.setText(self._t("node_server"))
        self.tunnel_node.title_label.setText(self._t("node_tunnel"))
        self.proxy_node.title_label.setText(self._t("node_proxy"))
        self.ssh_card_title.setText(self._t("card_ssh"))
        self.proxy_card_title.setText(self._t("card_proxy"))
        self.save_button.setText(self._t("btn_save"))
        self.settings_save_button.setText(self._t("btn_save"))

        field_map = {
            "name": "field_name",
            "username": "field_username",
            "host": "field_host",
            "port": "field_port",
            "key_path": "field_key_path",
            "proxy_host": "field_proxy_host",
            "proxy_port": "field_proxy_port",
            "remote_port": "field_remote_port",
        }
        for name, key in field_map.items():
            if name in self._field_labels:
                self._field_labels[name].setText(self._t(key))
        self.auth_label.setText(self._t("field_auth"))
        self.fields["host"].setPlaceholderText(self._t("field_host_ph"))
        self.fields["key_path"].setPlaceholderText(self._t("field_key_ph"))
        self.key_button.setText(self._t("btn_browse"))
        self.policy_summary_heading.setText(self._t("proxy_summary_label"))
        self.policy_config_button.setText(self._t("btn_proxy_settings"))
        self.local_test.setText(self._t("btn_probe_local"))
        self.lease_label.setText(self._t("lease_hint"))
        self.disable_button.setText(self._t("btn_disable"))
        self.disconnect_button.setText(self._t("btn_disconnect"))
        self.sync_button.setText(self._t("btn_sync"))
        self.log_heading.setText(self._t("log_title"))
        self.test_button.setText(self._t("btn_test_net"))
        self.delete_action.setText(self._t("menu_delete"))
        self.uninstall_action.setText(self._t("menu_uninstall"))
        self.clear_log_action.setText(self._t("menu_clear_log"))
        self.more_settings_action.setText(self._t("menu_settings"))
        self.more_updates_action.setText(self._t("menu_updates", ver=APP_VERSION))
        self.exit_action.setText(self._t("menu_exit"))

        # Settings Center texts
        self.settings_title_label.setText(self._t("settings_title"))
        self.settings_subtitle_label.setText(self._t("settings_subtitle"))
        self.back_dashboard_button.setText(self._t("btn_back_dashboard"))
        tab_keys = ("tab_general", "tab_proxy", "tab_mirrors", "tab_about")
        for btn, k in zip(self.settings_tab_buttons, tab_keys):
            btn.setText(self._t(k))
        self.sec_startup_title.setText(self._t("sec_startup"))
        self.autostart_box.setText(self._t("chk_autostart"))
        self.autostart_hint_label.setText(self._t("autostart_hint"))
        self.sec_look_title.setText(self._t("sec_appearance"))
        self.lbl_language.setText(self._t("lbl_language"))
        self.lbl_theme.setText(self._t("lbl_theme"))
        self.theme_box.blockSignals(True)
        self.theme_box.setItemText(0, self._t("theme_light"))
        self.theme_box.setItemText(1, self._t("theme_dark"))
        self.theme_box.setItemText(2, self._t("theme_system"))
        self.theme_box.blockSignals(False)

        self.sec_proxy_title.setText(self._t("sec_proxy_opts"))
        self.proxy_opts_note_label.setText(self._t("proxy_opts_note"))
        self.routing_box.setText(self._t("chk_routing"))
        self.routing_button.setText(self._t("btn_routing_rules"))
        self.relay_box.setText(self._t("chk_relay"))
        self.vscode_box.setText(self._t("chk_vscode"))
        self.vscode_hint_label.setText(self._t("vscode_hint"))

        self.sec_mirrors_title.setText(self._t("sec_mirrors_title"))
        self.mirrors_desc_label.setText(self._t("mirrors_desc"))
        self.mirrors_button.setText(self._t("btn_mirrors"))
        self.sec_about_title.setText(self._t("sec_about_title"))
        self.about_desc_label.setText(self._t("about_desc"))
        self.about_updater_button.setText(self._t("btn_open_updater"))
        self.about_github_button.setText(self._t("btn_open_github"))

        if self.tray:
            self.tray_show_action.setText(self._t("tray_show"))
            self.tray_settings_action.setText(self._t("tray_settings"))
            self.tray_update_action.setText(self._t("tray_update", ver=APP_VERSION))
            self.tray_exit_action.setText(self._t("tray_exit"))

        self.auth_change()
        self._refresh_policy_summary()
        self._buttons()

    def _refresh_policy_summary(self, *_):
        r_on = self.routing_box.isChecked()
        rel_on = self.relay_box.isChecked()
        vs_on = self.vscode_box.isChecked()
        self.policy_pill_routing.setText(self._t("tag_routing_on"))
        self.policy_pill_relay.setText(self._t("tag_relay_on"))
        self.policy_pill_vscode.setText(self._t("tag_vscode_on"))
        self.policy_pill_empty.setText(self._t("tag_all_off"))
        self.policy_pill_routing.setVisible(r_on)
        self.policy_pill_relay.setVisible(rel_on)
        self.policy_pill_vscode.setVisible(vs_on)
        self.policy_pill_empty.setVisible(not (r_on or rel_on or vs_on))

    def card(self, title):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(18, 15, 18, 15)
        layout.setSpacing(11)
        row = QHBoxLayout()
        heading = label(title, 12.5, bold=True)
        row.addWidget(heading)
        row.addStretch()
        layout.addLayout(row)
        return frame, layout, heading

    def button(self, text, callback=None, role="", symbol=None):
        result = QPushButton(text)
        result.setFont(font(11))
        result.setCursor(Qt.CursorShape.PointingHandCursor)
        if role:
            result.setObjectName(role)
        if symbol:
            result.setIcon(icon(symbol, THEMES[self.active_theme]["icon"], 18))
            self._icon_buttons.append((result, symbol, 18))
        if callback:
            result.clicked.connect(callback)
        return result

    def field(self, title, name, placeholder=""):
        frame = QWidget()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        lbl = label(title, 10.5, role="mutedLabel")
        self._field_labels[name] = lbl
        layout.addWidget(lbl)
        entry = QLineEdit()
        entry.setFont(font(12))
        entry.setPlaceholderText(placeholder)
        entry.setMinimumWidth(0)
        entry.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        entry.setAccessibleName(title)
        layout.addWidget(entry)
        self.fields[name] = entry
        return frame

    def value(self, name):
        w = self.fields[name]
        return w.currentText() if isinstance(w, QComboBox) else w.text()

    def fill(self, profile):
        self.profile_id = profile.id
        self.vscode_box.setChecked(profile.vscode_proxy)
        self.routing_box.setChecked(profile.smart_routing)
        self.relay_box.setChecked(profile.stable_relay)
        self.direct_domains = profile.direct_domains
        for key, widget in self.fields.items():
            widget.blockSignals(True)
            value = "" if key == "secret" else str(getattr(profile, key))
            widget.setCurrentText(value) if isinstance(widget, QComboBox) else widget.setText(value)
            widget.blockSignals(False)
        self.local_state = "unknown"
        self.probe_generation += 1
        self.error = ""
        self.auth_change()
        self._refresh_policy_summary()
        self.update_route()
        self.render_status()
        if self.auto_probe:
            QTimer.singleShot(200, self.probe_local)

    def read(self):
        values = {key: self.value(key).strip() for key in self.fields if key != "secret"}
        values["vscode_proxy"] = self.vscode_box.isChecked()
        values["smart_routing"] = self.routing_box.isChecked()
        values["stable_relay"] = self.relay_box.isChecked()
        values["direct_domains"] = self.direct_domains
        try:
            for key in ("port", "proxy_port", "remote_port"):
                values[key] = int(values[key])
        except ValueError:
            raise ValueError("端口需要填写 1–65535 的数字") from None
        return Profile(id=self.profile_id, **values).validate()

    def auth_change(self, *_):
        is_key = self.value("auth") == "SSH 密钥 / Agent"
        self.secret_label.setText(self._t("field_passphrase" if is_key else "field_password"))
        self.key_row.setVisible(is_key)
        self.fields["secret"].setPlaceholderText(self._t("field_passphrase_ph" if is_key else "field_secret_ph"))

    def edit_routing(self):
        dialog = QDialog(self)
        dialog.setWindowTitle(self._t("btn_routing_rules"))
        dialog.resize(560, 500)
        layout = QVBoxLayout(dialog)
        hint = label("名单中的域名及其子域名直连，其他地址使用代理。\n每行填写一个域名，不要填写 https:// 或路径。", 11, role="mutedLabel")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        editor = QPlainTextEdit(self.direct_domains.replace(",", "\n"))
        editor.setFont(font(11.5))
        layout.addWidget(editor)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        reset = buttons.addButton("恢复默认", QDialogButtonBox.ButtonRole.ResetRole)
        reset.clicked.connect(lambda: editor.setPlainText(DEFAULT_DIRECT_DOMAINS.replace(",", "\n")))

        def accept_rules():
            try:
                domains = normalize_domains(editor.toPlainText())
            except ValueError as exc:
                self.alert("域名无效", str(exc))
                return
            self.direct_domains = domains
            dialog.accept()

        buttons.accepted.connect(accept_rules)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()

    def update_route(self, *_):
        host = self.value("host").strip() or self._t("node_no_server")
        self.server_node.address.setText(host)
        self.tunnel_node.address.setText("127.0.0.1 : " + self.value("remote_port"))
        self.proxy_node.address.setText(self.value("proxy_host") + " : " + self.value("proxy_port"))

    def render_status(self):
        for node, status in zip(
            (self.server_node, self.tunnel_node, self.proxy_node),
            connection_status(self.state, self.activity, self.local_state, self.error, lang=self.settings.language),
        ):
            node.set_status(status)
        self.badge_lamp.set_tone(
            "good" if self.state == "enabled" else "pending" if self.state == "reconnecting" else "idle"
        )
        self.badge_text.setText(
            self._t("badge_on" if self.state == "enabled" else "badge_reconnecting" if self.state == "reconnecting" else "badge_off")
        )
        if self.state != "enabled":
            self.mode_pill.setText(self._t("telemetry_idle"))
        elif self.bridge.relay_active and self.bridge.tunnel_port:
            self.mode_pill.setText(self._t("telemetry_relay_badge", port=self.bridge.tunnel_port))
        else:
            self.mode_pill.setText(self._t("telemetry_direct_badge"))

    def refresh_list(self):
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for i, profile in enumerate(self.profiles):
            item = QListWidgetItem(profile.name)
            item.setToolTip(profile.name)
            self.profile_list.addItem(item)
            if profile.id == self.profile_id:
                self.profile_list.setCurrentRow(i)
        self.profile_list.blockSignals(False)
        self.profile_count.setText(str(len(self.profiles)))

    def select_profile(self, index):
        if not self.busy and self.state == "disconnected" and 0 <= index < len(self.profiles):
            self.fill(self.profiles[index])
            self._buttons()

    def new_profile(self):
        self.show_dashboard()
        self.profile_list.setCurrentRow(-1)
        self.fill(Profile())
        self._buttons()
        self.fields["name"].setFocus()
        self.fields["name"].selectAll()

    def save_profile(self):
        try:
            profile = self.read()
            updated = [profile if p.id == profile.id else p for p in self.profiles]
            if not any(p.id == profile.id for p in self.profiles):
                updated.append(profile)
            self.store.save(updated)
            self.profiles, self.profile_id = updated, profile.id
            self.refresh_list()
            self.update_route()
            self._refresh_policy_summary()
            self.log("配置已保存" if self.settings.language == "zh_CN" else "Profile saved")
            self._buttons()
            return profile
        except Exception as exc:
            self.alert("配置未保存", str(exc))
            return None

    def delete_profile(self):
        if self.busy or self.closing or self.state != "disconnected":
            return
        current = next((p for p in self.profiles if p.id == self.profile_id), None)
        if current is None:
            return
        answer = QMessageBox.question(
            self,
            "删除服务器",
            f"确定删除“{current.name}”（{current.username}@{current.host}:{current.port}）？\n\n"
            "仅删除本地保存的配置，不修改服务器上的文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        updated = [p for p in self.profiles if p.id != self.profile_id]
        try:
            self.store.save(updated)
            self.profiles = updated
            self.fill(updated[0] if updated else Profile())
            self.refresh_list()
            self._buttons()
            self.log(f"已删除服务器配置：{current.name}")
        except Exception as exc:
            self.alert("删除失败", str(exc))

    def import_profiles(self):
        if self.busy or self.closing or self.state != "disconnected":
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, "选择 SSH config 文件", str(Path.home() / ".ssh"), "所有文件 (*);;SSH 配置 (config *.conf)"
        )
        if not filename:
            return
        try:
            profiles, skipped = import_ssh_config(Path(filename))
            if not profiles:
                detail = "未找到可导入的 Host 配置。"
                if skipped:
                    detail = "这些配置使用了暂不支持的跳板机：" + "、".join(skipped)
                self.alert("未导入配置", filename + "\n\n" + detail)
                return
            added, duplicates = unique_imports(self.profiles, profiles)
            if added:
                updated = self.profiles + added
                self.store.save(updated)
                self.profiles = updated
                self.fill(added[0])
                self.refresh_list()
                self._buttons()
            summary = f"新增 {len(added)} 个服务器，跳过 {len(duplicates)} 个重复配置。"
            self.log(f"从 {filename} 导入：{summary}")
            if skipped:
                summary += "\n跳板机配置已跳过：" + "、".join(skipped)
            self.alert("导入完成", summary, info=True)
        except Exception as exc:
            self.alert("导入失败", str(exc))

    def browse_key(self):
        filename, _ = QFileDialog.getOpenFileName(self, "选择 SSH 私钥", str(Path.home() / ".ssh"))
        if filename:
            self.fields["key_path"].setText(filename)

    def connect_server(self):
        profile = self.save_profile()
        if not profile:
            return
        secret = self.value("secret")
        if profile.auth == "密码登录" and not secret:
            self.fields["secret"].setFocus()
            self.alert("请填写密码", "密码仅用于本次 SSH 登录，不会保存。", info=True)
            return
        self.work(lambda: self.bridge.connect(copy.deepcopy(profile), secret), "正在连接服务器…", "connect")

    def proxy_changed(self, *_):
        self.local_state = "unknown"
        self.probe_generation += 1
        self.render_status()
        if self.auto_probe:
            self.probe_debounce.start(450)

    def probe_local(self, manual=False):
        if self.probe_running or self.closing:
            return
        try:
            host, port = self.value("proxy_host").strip(), int(self.value("proxy_port"))
            if not host or not 1 <= port <= 65535:
                raise ValueError()
        except ValueError:
            self.local_state = "unknown"
            self.render_status()
            if manual:
                self.alert("端口无效", "请填写代理地址和 1–65535 的端口")
            return
        generation = self.probe_generation
        self.probe_running = True
        self.local_state = "checking"
        self._buttons()
        self.render_status()

        def runner():
            try:
                with socket.create_connection((host, port), timeout=2):
                    pass
                result = "up"
            except OSError:
                result = "down"
            self.emit("probe", (generation, result, manual, host, port))

        threading.Thread(target=runner, daemon=True).start()

    def copy_sync(self):
        QApplication.clipboard().setText(SYNC_COMMAND)
        self.log("同步命令已复制。首次请在远程 Bash 中执行；以后切换先按一次 Enter。")

    def show_help(self):
        self.alert(
            "使用说明",
            "1. 打开本机代理软件，填写 HTTP / Mixed 端口。\n"
            "2. 连接服务器，点击“开启代理”。\n"
            "3. 首次在已有 Bash 终端执行“复制同步命令”提供的命令。\n"
            "4. 之后每次切换开关，先在终端按一次 Enter。\n\n"
            "在左侧“设置”中可配置开机自启、界面语言、浅/深色主题、国内镜像直连、固定代理入口、VS Code/Antigravity 集成以及镜像源管理。\n\n"
            "点击右上角 × 会隐藏到系统托盘，SSH 和代理继续工作。\n"
            "点击托盘图标显示窗口；右键图标选择“退出软件”才会断开并结束程序。\n\n"
            "默认启用“固定代理入口”与“国内镜像直连”：断线重连后 Antigravity / VS Code / Codex 常驻进程无需重启，国内镜像自动直连。\n"
            "异常断线后租约最长 45 秒到期；终端在下一次提示符时恢复原设置。",
            info=True,
        )

    def show_updates(self):
        if self.closing:
            return
        if not self.isVisible():
            self.restore_from_tray()
        dialog = UpdateDialog(self, app_dir=self.store.directory, current_version=APP_VERSION, auto_check=True)
        dialog.exec()

    def show_mirrors(self):
        if not self.bridge.connected:
            self.alert("尚未连接", "请先连接服务器，再打开镜像源管理。")
            return
        dialog = MirrorDialog(self, RemoteMirrors(self.bridge, ASSET_DIR))
        self.mirror_dialog = dialog
        try:
            dialog.exec()
        finally:
            self.mirror_dialog = None
            if self.closing:
                self.close()

    def uninstall(self):
        if (
            QMessageBox.question(
                self,
                "移除自动配置",
                "关闭代理、停止固定入口中继、恢复本工具管理的编辑器代理设置，并移除 Bash 同步入口？\n其他配置和备份将保留。",
            )
            == QMessageBox.StandardButton.Yes
        ):
            self.work(self.bridge.uninstall, "正在移除自动配置…", "disable")

    def alert(self, title, text, info=False):
        (QMessageBox.information if info else QMessageBox.warning)(self, title, text)

    def emit(self, kind, value):
        self.events.received.emit(kind, value)

    def confirm_host(self, hostname, kind, fingerprint):
        done, response = threading.Event(), {"ok": False}
        self.emit("hostkey", (hostname, kind, fingerprint, response, done))
        while not done.wait(0.2):
            if self.closing:
                return False
        return response["ok"]

    def work(self, fn, message, activity=""):
        if self.busy:
            return
        self.busy, self.activity, self.error = True, activity, ""
        self._buttons()
        self.render_status()
        self.log(message)

        def runner():
            try:
                fn()
            except Exception as exc:
                if isinstance(exc, paramiko.BadHostKeyException):
                    reason = "服务器指纹已变化，连接已拒绝。请先核实服务器是否更换。"
                elif isinstance(exc, paramiko.AuthenticationException):
                    reason = "SSH 登录失败，请检查用户名、密码或密钥。"
                elif isinstance(exc, paramiko.PasswordRequiredException):
                    reason = "私钥已加密，请填写密钥口令。"
                else:
                    reason = str(exc)
                self.emit("error", (activity, reason))
            finally:
                self.emit("done", "")

        threading.Thread(target=runner, daemon=True).start()

    @Slot(str, object)
    def receive(self, kind, value):
        if kind == "log":
            self.log(value)
        elif kind == "remote_port":
            profile_id, port = value
            if self.profile_id == profile_id:
                self.fields["remote_port"].setText(str(port))
            updated = copy.deepcopy(self.profiles)
            for profile in updated:
                if profile.id == profile_id:
                    profile.remote_port = port
                    try:
                        self.store.save(updated)
                    except Exception as exc:
                        self.log(f"当前隧道已改用 {port}，但端口未能保存：{exc}。请稍后点击“保存配置”。")
                    else:
                        self.profiles = updated
                        self.log(f"服务器代理端口已自动保存为 {port}。")
                    break
        elif kind == "state":
            previous = self.state
            self.state = value
            if value == "connected":
                self.fields["secret"].clear()
            if value == "enabled":
                self._prev_bytes_up = self.bridge.bytes_up
                self._prev_bytes_down = self.bridge.bytes_down
                self._last_tick_ts = time.monotonic()
            else:
                self._last_up_bps = 0.0
                self._last_down_bps = 0.0
                self.sparkline.reset()
            self.render_status()
            self._buttons()
            self.tick()
            if value == "disconnected" and previous != "disconnected" and not self.closing and not self.isVisible():
                self.notify_tray("SSH 连接已断开", "请点击托盘图标打开窗口，查看日志并重新连接。")
        elif kind == "error":
            self.error, reason = value
            self.render_status()
            self.log("操作未完成：" + reason)
            if not self.closing:
                if self.isVisible():
                    self.alert("操作未完成", reason)
                else:
                    self.notify_tray("操作未完成", "请点击托盘图标打开窗口查看日志。")
        elif kind == "done":
            self.busy, self.activity = False, ""
            self._buttons()
            self.render_status()
            if self.closing:
                self.close()
        elif kind == "probe":
            generation, result, manual, host, port = value
            self.probe_running = False
            self._buttons()
            if generation == self.probe_generation:
                self.local_state = result
                self.render_status()
                if manual:
                    self.log(f"{host}:{port} " + ("端口可达" if result == "up" else "端口不可达"))
            elif self.auto_probe:
                QTimer.singleShot(100, self.probe_local)
        elif kind == "hostkey":
            hostname, algorithm, fingerprint, response, done = value
            try:
                if not self.closing and not self.isVisible():
                    self.restore_from_tray()
                response["ok"] = (
                    not self.closing
                    and QMessageBox.question(
                        self,
                        "确认服务器指纹",
                        f"服务器：{hostname}\n类型：{algorithm}\n\n{fingerprint}\n\n是否信任并保存此指纹？",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No,
                    )
                    == QMessageBox.StandardButton.Yes
                )
            finally:
                done.set()

    def log(self, message):
        self.log_text.appendPlainText(time.strftime("%H:%M:%S") + "   " + message)
        bar = self.log_text.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _buttons(self):
        free, offline = not self.busy and not self.closing, self.state == "disconnected"
        for field in self.fields.values():
            field.setEnabled(free and offline)
        self.vscode_box.setEnabled(free and offline)
        self.routing_box.setEnabled(free and offline)
        self.relay_box.setEnabled(free and offline)
        for button in self.edit_buttons:
            button.setEnabled(free and offline)
        self.profile_list.setEnabled(free and offline)
        self.connect_button.setEnabled(free and offline)
        self.enable_button.setEnabled(free and self.state == "connected")
        self.disable_button.setEnabled(free and self.state in ("connected", "enabled"))
        self.disconnect_button.setEnabled(free and not offline)
        self.local_test.setEnabled(free and not self.probe_running)
        self.test_button.setEnabled(free and self.state == "enabled")
        self.sync_button.setEnabled(free and not offline)
        can_delete = free and offline and any(p.id == self.profile_id for p in self.profiles)
        self.delete_action.setEnabled(can_delete)
        self.delete_button.setEnabled(can_delete)
        self.uninstall_action.setEnabled(free and self.state in ("connected", "enabled"))
        connected_ready = free and self.state in ("connected", "enabled")
        self.mirrors_button.setEnabled(connected_ready)
        self.mirrors_status_label.setText(self._t("mirrors_ready" if connected_ready else "mirrors_need_conn"))
        self.connect_button.setText(self._t("btn_connecting" if self.activity == "connect" else "btn_connect"))
        self.enable_button.setText(self._t("btn_enabling" if self.activity == "enable" else "btn_enable"))
        self.exit_action.setEnabled(not self.closing)
        self.update_tray()

    def tick(self):
        now = time.monotonic()
        dt = max(0.2, now - self._last_tick_ts)
        self._last_tick_ts = now
        if self.state == "enabled":
            cur_up, cur_down = self.bridge.bytes_up, self.bridge.bytes_down
            up_bps = max(0.0, (cur_up - self._prev_bytes_up) / dt)
            down_bps = max(0.0, (cur_down - self._prev_bytes_down) / dt)
            self._prev_bytes_up, self._prev_bytes_down = cur_up, cur_down
            self._last_up_bps, self._last_down_bps = up_bps, down_bps
            self.sparkline.push(up_bps, down_bps)
            elapsed = max(0, int(now - self.bridge.started)) if self.bridge.started else 0
            self.speed_up_label.setText(f"↑ {_fmt_rate(up_bps)}")
            self.speed_down_label.setText(f"↓ {_fmt_rate(down_bps)}")
            self.streams_label.setText(f"{self._t('telemetry_conns')} {self.bridge.active_relays}")
            self.total_traffic_label.setText(f"{self._t('telemetry_total')} ↑ {_fmt_bytes(cur_up)} / ↓ {_fmt_bytes(cur_down)}")
            self.uptime_label.setText(f"{self._t('telemetry_uptime')} {_fmt_duration(elapsed)}")
            self.traffic.setText(f"↑ {_fmt_rate(up_bps)}  ↓ {_fmt_rate(down_bps)}")
        else:
            self._prev_bytes_up = self._prev_bytes_down = 0
            self._last_up_bps = self._last_down_bps = 0.0
            self.speed_up_label.setText("↑ 0.0 KB/s")
            self.speed_down_label.setText("↓ 0.0 KB/s")
            self.streams_label.setText(f"{self._t('telemetry_conns')} 0")
            self.total_traffic_label.setText(f"{self._t('telemetry_total')} 0.0 KB")
            self.uptime_label.setText(f"{self._t('telemetry_uptime')} 00:00")
            self.traffic.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.glass_available:
            self.glass_available = apply_backdrop(int(self.winId()), dark=(self.active_theme == "dark"))

    def nativeEvent(self, event_type, message):
        if os.name == "nt" and not self.isMaximized():
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x84:
                point = self.mapFromGlobal(QCursor.pos())
                x, y, w, h, edge = point.x(), point.y(), self.width(), self.height(), 6
                if 0 <= x < w and 0 <= y < h:
                    left, right, top, bottom = x < edge, x >= w - edge, y < edge, y >= h - edge
                    hit = (
                        13 if top and left else 14 if top and right else 16 if bottom and left
                        else 17 if bottom and right else 10 if left else 11 if right
                        else 12 if top else 15 if bottom else 0
                    )
                    if hit:
                        return True, hit
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event: QCloseEvent):
        if not self.closing:
            event.ignore()
            self.hide_to_tray()
            return
        if self.busy:
            event.ignore()
            return
        if self.bridge.client or self.bridge.reconnecting:
            event.ignore()
            self.work(self.bridge.disconnect, "正在关闭代理并退出…", "disconnect")
        else:
            for timer in (self.probe_timer, self.probe_debounce, self.tick_timer):
                timer.stop()
            if self.tray:
                self.tray.hide()
            event.accept()
            if not self._exit_finished:
                self._exit_finished = True
                self.exit_completed.emit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(font(12))
    app.setApplicationName(APP_NAME)
    smoke = len(sys.argv) == 3 and sys.argv[1] == "--smoke-test"
    start_minimized = "--minimized" in sys.argv[1:]
    guard = None
    if not smoke:
        guard = InstanceGuard(APP_DIR, app)
        try:
            if not guard.acquire_or_activate():
                return
        except Exception as exc:
            QMessageBox.warning(None, APP_NAME, str(exc))
            return
        app.aboutToQuit.connect(guard.close)
    window = App(auto_probe=not smoke)
    if guard:
        guard.activated.connect(window.restore_from_tray)
    window.exit_completed.connect(app.quit)
    app.commitDataRequest.connect(lambda _session: window.request_exit())
    if start_minimized and not smoke:
        window.hide_to_tray(silent=True)
    else:
        window.show()
    if smoke:
        report = Path(sys.argv[2]).resolve()

        def check_runtime():
            result = {"ok": False}
            try:
                assert (ASSET_DIR / "remote_hook.sh").is_file()
                assert (ASSET_DIR / "remote_control.sh").is_file()
                assert (ASSET_DIR / "remote_relay.py").is_file()
                assert (ASSET_DIR / "mirrors_worker.py").is_file()
                app_icon = QIcon(str(ASSET_DIR / "assets" / "bridge.ico"))
                assert not app_icon.isNull()
                assert not QIcon(str(ASSET_DIR / "assets" / "bridge-mark.png")).isNull()
                assert window.state == "disconnected"
                assert window.connect_button.isEnabled()
                assert not window.enable_button.isEnabled()
                assert not window.value("secret")
                assert window.proxy_node.lamp.tone == "idle"
                assert window.vscode_box.text() == "同时配置 VS Code / Codex"
                assert window.routing_box.text() == "国内镜像直连"
                assert window.relay_box.isChecked()
                assert ".modelscope.cn" in window.direct_domains
                assert window.mirrors_button.text() == "镜像源管理"
                assert not window.mirrors_button.isEnabled()
                assert window.tray.contextMenu() is window.tray_menu
                assert not app.quitOnLastWindowClosed()
                window._tray_notified = True
                window.close()
                app.processEvents()
                assert not window.closing and window.tick_timer.isActive()
                if window.tray_available():
                    assert not window.isVisible()
                else:
                    assert window.isMinimized()
                window.restore_from_tray()
                assert window.isVisible() and not window.isMinimized()
                result = {
                    "ok": True,
                    "version": APP_VERSION,
                    "paramiko": paramiko.__version__,
                    "ui": "Qt",
                    "vscode_integration": True,
                    "smart_routing": True,
                    "stable_relay": True,
                    "mirror_manager": True,
                    "settings_center": True,
                    "live_telemetry": True,
                    "background_tray": True,
                    "reverse_link_logo": True,
                    "updater_ready": hasattr(window, "update_button") and hasattr(window, "show_updates"),
                    "tray_available": window.tray_available(),
                    "size": [window.width(), window.height()],
                    "backdrop": window.glass_available,
                    "font_families": app.font().families(),
                }
            except Exception as exc:
                result["error"] = str(exc)
            finally:
                report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                window.request_exit()

        QTimer.singleShot(800, check_runtime)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
