"""SSH Proxy Bridge: a compact glass UI with independent link indicators."""
from __future__ import annotations

import copy
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

import paramiko
from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QCursor, QIcon
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSystemTrayIcon, QVBoxLayout, QWidget,
)

from bridge import APP_DIR, ASSET_DIR, Bridge, Profile, ProfileStore, SYNC_COMMAND, import_ssh_config, unique_imports
from single_instance import InstanceGuard
from desktop_ui import MUTED, STYLE, Lamp, StatusNode, TitleBar, apply_backdrop, font, icon, label
from ui_state import connection_status
from routing import DEFAULT_DIRECT_DOMAINS, normalize_domains
from mirrors import RemoteMirrors
from mirrors_ui import MirrorDialog
from updater import evaluate_startup_transaction
from updater_ui import UpdateDialog
from version import APP_VERSION


class Events(QObject):
    received = Signal(str, object)


class App(QMainWindow):
    exit_completed = Signal()

    def __init__(self, store=None, auto_probe=True):
        super().__init__()
        self.setWindowTitle("SSH Proxy Bridge · 远程代理")
        # A custom title bar still needs native system/minimize/maximize styles:
        # Windows uses them when an active window's taskbar button is clicked.
        self.setWindowFlags(Qt.WindowType.Window | Qt.WindowType.FramelessWindowHint |
                            Qt.WindowType.WindowSystemMenuHint | Qt.WindowType.WindowMinMaxButtonsHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setMinimumSize(1040, 660)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1240, screen.width() - 60), min(880, screen.height() - 60))
        self.move(screen.center() - self.rect().center())
        self.setWindowIcon(QIcon(str(ASSET_DIR / "assets" / "bridge.ico")))
        self.setStyleSheet(STYLE)
        self.events = Events(self)
        self.events.received.connect(self.receive)
        self.store = store or ProfileStore()
        self.load_error = ""
        try:
            self.profiles = self.store.load()
        except Exception as exc:
            self.profiles, self.load_error = [], str(exc)
        self.bridge = Bridge(self.emit, self.confirm_host)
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
        self._build()
        self.fill(self.profiles[0] if self.profiles else Profile())
        self.refresh_list()
        self._buttons()
        self.log("就绪")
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
        self.tray_show_action = self.tray_menu.addAction("显示窗口", self.restore_from_tray)
        self.tray_status_action = self.tray_menu.addAction("未连接服务器")
        self.tray_status_action.setEnabled(False)
        self.tray_menu.addSeparator()
        self.tray_update_action = self.tray_menu.addAction(f"检查更新 (v{APP_VERSION})", self.show_updates)
        self.tray_menu.addSeparator()
        self.tray_exit_action = self.tray_menu.addAction("退出软件（断开连接）", self.request_exit)
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.messageClicked.connect(self.restore_from_tray)
        self.tray.show()
        self.update_tray()

    def update_tray(self):
        if not self.tray:
            return
        status = {"disconnected": "未连接服务器", "connected": "SSH 已连接 · 代理关闭",
                  "enabled": "SSH 已连接 · 代理开启", "reconnecting": "连接中断 · 自动重连中"}.get(self.state, self.state)
        if self.closing:
            status = "正在退出，完成清理后断开连接"
        self.tray.setToolTip("SSH Proxy Bridge\n" + status)
        self.tray_status_action.setText(status)
        self.tray_exit_action.setEnabled(not self.closing)

    def tray_available(self):
        return bool(self.tray and self.tray.isVisible() and QSystemTrayIcon.isSystemTrayAvailable())

    def notify_tray(self, title, message):
        if self.tray_available() and QSystemTrayIcon.supportsMessages():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 4000)

    def hide_to_tray(self):
        if self.tray_available():
            if self.isVisible():
                self._restore_maximized = self.isMaximized()
            self.hide()
            if not self._tray_notified:
                self._tray_notified = True
                self.notify_tray("软件继续在后台运行", "窗口已隐藏，已有连接继续运行。点击此图标显示窗口，右键菜单可退出软件。")
            self.log("窗口已隐藏到右下角系统托盘；已有连接继续运行。")
        else:
            # Never hide the only way to recover the window on a desktop without a tray.
            self.showMinimized()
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
        outer.addWidget(TitleBar(self))
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(221)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(19, 23, 19, 22)
        side.setSpacing(9)
        side.addWidget(label("Proxy Bridge", 21, bold=True))
        side.addSpacing(25)
        row = QHBoxLayout()
        row.addWidget(label("服务器", 11, MUTED))
        row.addStretch()
        self.profile_count = label("0", 11, MUTED)
        row.addWidget(self.profile_count)
        side.addLayout(row)
        self.profile_list = QListWidget()
        self.profile_list.setFont(font(13))
        self.profile_list.currentRowChanged.connect(self.select_profile)
        side.addWidget(self.profile_list, 1)
        for text, symbol, fn in (("新建配置", "plus", self.new_profile), ("导入配置", "file", self.import_profiles)):
            button = self.button(text, fn, "ghost", symbol)
            button.setStyleSheet("text-align: left; padding: 11px 12px;")
            side.addWidget(button)
            self.edit_buttons.append(button)
        self.delete_button = self.button("删除服务器", self.delete_profile, "ghost")
        self.delete_button.setStyleSheet("text-align: left; padding: 11px 12px;")
        self.delete_button.setToolTip("删除左侧选中的本地配置，不修改服务器上的文件")
        side.addWidget(self.delete_button)
        self.mirrors_button = self.button("镜像源管理", self.show_mirrors, "ghost", "globe")
        self.mirrors_button.setToolTip("连接服务器后，检查环境、镜像源和代理分流，预览并备份用户级源配置")
        side.addWidget(self.mirrors_button)
        body.addWidget(sidebar)
        main = QWidget()
        main.setObjectName("main")
        self.main_layout = QVBoxLayout(main)
        self.main_layout.setContentsMargins(26, 20, 26, 20)
        self.main_layout.setSpacing(17)
        body.addWidget(main, 1)
        head = QHBoxLayout()
        head.addWidget(label("远程代理", 25, bold=True))
        head.addStretch()
        self.badge = QFrame()
        self.badge.setObjectName("badge")
        badge_layout = QHBoxLayout(self.badge)
        badge_layout.setContentsMargins(10, 5, 14, 5)
        badge_layout.setSpacing(4)
        self.badge_lamp = Lamp()
        self.badge_text = label("代理关闭", 11)
        badge_layout.addWidget(self.badge_lamp)
        badge_layout.addWidget(self.badge_text)
        head.addWidget(self.badge)
        help_button = self.button("使用说明", self.show_help, "ghost")
        help_button.setToolTip("查看首次使用、终端同步与断线恢复说明")
        head.addWidget(help_button)
        self.update_button = self.button(f"v{APP_VERSION} · 更新", self.show_updates, "ghost")
        self.update_button.setToolTip("检查 GitHub Releases 新版本、校验完整性与历史版本回滚")
        head.addWidget(self.update_button)
        self.main_layout.addLayout(head)
        overview = QFrame()
        overview.setObjectName("overview")
        flow = QHBoxLayout(overview)
        flow.setContentsMargins(6, 3, 6, 3)
        flow.setSpacing(0)
        self.server_node = StatusNode("远程服务器", "server")
        self.tunnel_node = StatusNode("反向隧道", "link")
        self.proxy_node = StatusNode("本机代理", "globe")
        for i, node in enumerate((self.server_node, self.tunnel_node, self.proxy_node)):
            if i:
                arrow = QLabel()
                arrow.setPixmap(icon("arrow", "#B8BFB0").pixmap(24, 24))
                flow.addWidget(arrow)
            flow.addWidget(node, 1)
        self.server_node.setToolTip("来自本工具建立的 SSH 连接状态")
        self.tunnel_node.setToolTip("服务器回环端口的 SSH 反向转发状态")
        self.proxy_node.setToolTip("每 7 秒检查本机 TCP 端口；外网出口请使用“测试外网”验证")
        self.main_layout.addWidget(overview)
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        form_body = QWidget()
        self.form_scroll.setWidget(form_body)
        forms = QHBoxLayout(form_body)
        forms.setContentsMargins(0, 0, 0, 0)
        forms.setSpacing(15)
        ssh, left = self.card("服务器连接")
        proxy, right = self.card("代理设置")
        forms.addWidget(ssh, 3)
        forms.addWidget(proxy, 2)
        self.main_layout.addWidget(self.form_scroll, 1)
        self.save_button = self.button("保存配置", self.save_profile, "ghost")
        left.itemAt(0).layout().addWidget(self.save_button)
        self.edit_buttons.append(self.save_button)
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        left.addLayout(grid)
        grid.addWidget(self.field("配置名称", "name"), 0, 0)
        grid.addWidget(self.field("SSH 用户名", "username"), 0, 1)
        address_row = QWidget()
        ar = QHBoxLayout(address_row)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.setSpacing(12)
        ar.addWidget(self.field("服务器地址", "host", "IP / 域名"), 1)
        port_field = self.field("SSH 端口", "port")
        port_field.setFixedWidth(90)
        ar.addWidget(port_field)
        grid.addWidget(address_row, 1, 0, 1, 2)
        auth_field = QWidget()
        al = QVBoxLayout(auth_field)
        al.setContentsMargins(0, 0, 0, 0)
        al.setSpacing(6)
        al.addWidget(label("登录方式", 10.5, MUTED))
        self.auth_box = QComboBox()
        self.auth_box.addItems(["密码登录", "SSH 密钥 / Agent"])
        self.auth_box.setFont(font(12))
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
        right.addWidget(self.field("本机代理地址", "proxy_host"))
        ports = QHBoxLayout()
        ports.setSpacing(12)
        ports.addWidget(self.field("HTTP / Mixed 端口", "proxy_port"), 1)
        ports.addWidget(self.field("服务器代理端口", "remote_port"), 1)
        self.fields["proxy_port"].setToolTip("填写代理软件的 HTTP 或 Mixed 端口；暂不支持纯 SOCKS 端口")
        self.fields["remote_port"].setToolTip("在服务器上监听的回环端口，与 VS Code 的 Ports 面板独立")
        right.addLayout(ports)
        routing_row = QHBoxLayout()
        self.routing_box = QCheckBox("国内镜像直连")
        self.routing_box.setFont(font(11.5))
        self.routing_box.setToolTip("按直连域名名单自动分流；其他地址继续使用代理。对之后启动且支持 NO_PROXY 的程序生效。")
        routing_row.addWidget(self.routing_box)
        routing_row.addStretch()
        self.routing_button = self.button("分流规则", self.edit_routing, "ghost")
        routing_row.addWidget(self.routing_button)
        self.edit_buttons.append(self.routing_button)
        right.addLayout(routing_row)
        self.relay_box = QCheckBox("固定代理入口（常驻进程免重启）")
        self.relay_box.setFont(font(11.5))
        self.relay_box.setToolTip(
            "在服务器部署轻量级回环动态中继，对外保持固定代理端口，断线重连或更换隧道端口后 "
            "Antigravity / VS Code / Codex 等常驻进程无需重启，彻底避免端口漂移导致的 connection refused / HTTP 502。"
        )
        right.addWidget(self.relay_box)
        self.vscode_box = QCheckBox("同时配置 VS Code / Codex")
        self.vscode_box.setFont(font(11.5))
        self.vscode_box.setToolTip("开启代理时配置远程 VS Code（存在 Antigravity Remote 时同步配置）；恢复直连或正常退出时还原，保留原设置与注释。")
        right.addWidget(self.vscode_box)
        vscode_hint = label("切换后，请在远程 VS Code 中重载窗口。", 10, MUTED)
        vscode_hint.setWordWrap(True)
        right.addWidget(vscode_hint)
        right.addStretch()
        proxy_bottom = QHBoxLayout()
        self.local_test = self.button("检测端口", lambda: self.probe_local(manual=True), "ghost", "globe")
        proxy_bottom.addWidget(self.local_test)
        proxy_bottom.addStretch()
        lease = label("45s 自动回退", 10.5, MUTED)
        lease.setToolTip("异常断线后租约最长 45 秒到期；已同步 Bash 终端在下一次提示符时恢复原设置")
        proxy_bottom.addWidget(lease)
        right.addLayout(proxy_bottom)
        actions = QHBoxLayout()
        actions.setSpacing(9)
        self.connect_button = self.button("连接服务器", self.connect_server, "primary")
        self.enable_button = self.button("开启代理", lambda: self.work(self.bridge.enable, "正在开启代理…", "enable"), "primary")
        self.disable_button = self.button("恢复直连", lambda: self.work(self.bridge.disable, "正在恢复直连…", "disable"))
        self.disconnect_button = self.button("断开 SSH", lambda: self.work(self.bridge.disconnect, "正在断开…", "disconnect"), "ghost")
        for b in (self.connect_button, self.enable_button, self.disable_button): actions.addWidget(b)
        actions.addStretch()
        self.sync_button = self.button("复制同步命令", self.copy_sync, "ghost", "copy")
        self.sync_button.setToolTip("首次开启后，在已有远程 Bash 终端执行一次；之后每次切换先按一次 Enter")
        actions.addWidget(self.sync_button)
        actions.addWidget(self.disconnect_button)
        self.main_layout.addLayout(actions)
        log_header = QHBoxLayout()
        log_header.addWidget(label("连接动态", 12, bold=True))
        log_header.addStretch()
        self.traffic = label("", 10.5, MUTED)
        log_header.addWidget(self.traffic)
        self.test_button = self.button("测试外网", lambda: self.work(self.bridge.test_proxy, "正在测试外网…", "test"), "ghost")
        log_header.addWidget(self.test_button)
        more = self.button("", None, "ghost", "more")
        more.setFixedWidth(37)
        more.setToolTip("更多操作")
        self.more_menu = QMenu(self)
        self.delete_action = self.more_menu.addAction("删除当前配置", self.delete_profile)
        self.uninstall_action = self.more_menu.addAction("移除服务器自动配置", self.uninstall)
        self.more_menu.addSeparator()
        self.more_menu.addAction("清空日志", lambda: self.log_text.clear())
        self.more_menu.addAction(f"版本与更新 (v{APP_VERSION})", self.show_updates)
        self.more_menu.addSeparator()
        self.exit_action = self.more_menu.addAction("退出软件（断开连接）", self.request_exit)
        more.clicked.connect(lambda: self.more_menu.exec(more.mapToGlobal(QPoint(0, more.height()))))
        log_header.addWidget(more)
        self.main_layout.addLayout(log_header)
        self.log_text = QPlainTextEdit()
        self.log_text.setFont(font(11))
        self.log_text.setReadOnly(True)
        self.log_text.setMaximumBlockCount(350)
        self.log_text.setMinimumHeight(74)
        self.log_text.setMaximumHeight(130)
        self.main_layout.addWidget(self.log_text)

    def card(self, title):
        frame = QFrame()
        frame.setObjectName("card")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(20, 17, 20, 17)
        layout.setSpacing(13)
        row = QHBoxLayout()
        row.addWidget(label(title, 13, bold=True))
        row.addStretch()
        layout.addLayout(row)
        return frame, layout

    def button(self, text, callback=None, role="", symbol=None):
        result = QPushButton(text)
        result.setFont(font(11.5))
        result.setCursor(Qt.CursorShape.PointingHandCursor)
        if role: result.setObjectName(role)
        if symbol: result.setIcon(icon(symbol, "#707A65", 19))
        if callback: result.clicked.connect(callback)
        return result

    def field(self, title, name, placeholder=""):
        frame = QWidget()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(label(title, 10.5, MUTED))
        entry = QLineEdit()
        entry.setFont(font(12.5))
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
        self.update_route()
        self.render_status()
        if self.auto_probe: QTimer.singleShot(200, self.probe_local)

    def read(self):
        values = {key: self.value(key).strip() for key in self.fields if key != "secret"}
        values["vscode_proxy"] = self.vscode_box.isChecked()
        values["smart_routing"] = self.routing_box.isChecked()
        values["stable_relay"] = self.relay_box.isChecked()
        values["direct_domains"] = self.direct_domains
        try:
            for key in ("port", "proxy_port", "remote_port"): values[key] = int(values[key])
        except ValueError:
            raise ValueError("端口需要填写 1–65535 的数字") from None
        return Profile(id=self.profile_id, **values).validate()

    def auth_change(self, *_):
        is_key = self.value("auth") == "SSH 密钥 / Agent"
        self.secret_label.setText("密钥口令" if is_key else "登录密码")
        self.key_row.setVisible(is_key)
        self.fields["secret"].setPlaceholderText("无口令可留空" if is_key else "仅本次使用")

    def edit_routing(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("分流规则")
        dialog.resize(560, 500)
        layout = QVBoxLayout(dialog)
        hint = label("名单中的域名及其子域名直连，其他地址使用代理。\n每行填写一个域名，不要填写 https:// 或路径。", 11, MUTED)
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
        host = self.value("host").strip() or "未选择服务器"
        self.server_node.address.setText(host)
        self.tunnel_node.address.setText("127.0.0.1 : " + self.value("remote_port"))
        self.proxy_node.address.setText(self.value("proxy_host") + " : " + self.value("proxy_port"))

    def render_status(self):
        for node, status in zip((self.server_node, self.tunnel_node, self.proxy_node),
                                connection_status(self.state, self.activity, self.local_state, self.error)):
            node.set_status(status)
        self.badge_lamp.set_tone("good" if self.state == "enabled" else "pending" if self.state == "reconnecting" else "idle")
        self.badge_text.setText("代理使用中" if self.state == "enabled" else "自动重连中" if self.state == "reconnecting" else "代理关闭")

    def refresh_list(self):
        self.profile_list.blockSignals(True)
        self.profile_list.clear()
        for i, profile in enumerate(self.profiles):
            item = QListWidgetItem(profile.name)
            item.setToolTip(profile.name)
            self.profile_list.addItem(item)
            if profile.id == self.profile_id: self.profile_list.setCurrentRow(i)
        self.profile_list.blockSignals(False)
        self.profile_count.setText(str(len(self.profiles)))

    def select_profile(self, index):
        if not self.busy and self.state == "disconnected" and 0 <= index < len(self.profiles):
            self.fill(self.profiles[index])
            self._buttons()

    def new_profile(self):
        self.profile_list.setCurrentRow(-1)
        self.fill(Profile())
        self._buttons()
        self.fields["name"].setFocus()
        self.fields["name"].selectAll()

    def save_profile(self):
        try:
            profile = self.read()
            updated = [profile if p.id == profile.id else p for p in self.profiles]
            if not any(p.id == profile.id for p in self.profiles): updated.append(profile)
            self.store.save(updated)
            self.profiles, self.profile_id = updated, profile.id
            self.refresh_list()
            self.update_route()
            self.log("配置已保存")
            self._buttons()
            return profile
        except Exception as exc:
            self.alert("配置未保存", str(exc))
            return None

    def delete_profile(self):
        if self.busy or self.closing or self.state != "disconnected": return
        current = next((p for p in self.profiles if p.id == self.profile_id), None)
        if current is None: return
        answer = QMessageBox.question(self, "删除服务器",
            f"确定删除“{current.name}”（{current.username}@{current.host}:{current.port}）？\n\n"
            "仅删除本地保存的配置，不修改服务器上的文件。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes: return
        updated = [p for p in self.profiles if p.id != self.profile_id]
        try:
            self.store.save(updated)
            self.profiles = updated
            self.fill(updated[0] if updated else Profile())
            self.refresh_list()
            self._buttons()
            self.log(f"已删除服务器配置：{current.name}")
        except Exception as exc: self.alert("删除失败", str(exc))

    def import_profiles(self):
        if self.busy or self.closing or self.state != "disconnected": return
        filename, _ = QFileDialog.getOpenFileName(self, "选择 SSH config 文件", str(Path.home() / ".ssh"), "所有文件 (*);;SSH 配置 (config *.conf)")
        if not filename: return
        try:
            profiles, skipped = import_ssh_config(Path(filename))
            if not profiles:
                detail = "未找到可导入的 Host 配置。"
                if skipped: detail = "这些配置使用了暂不支持的跳板机：" + "、".join(skipped)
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
            if skipped: summary += "\n跳板机配置已跳过：" + "、".join(skipped)
            self.alert("导入完成", summary, info=True)
        except Exception as exc: self.alert("导入失败", str(exc))

    def browse_key(self):
        filename, _ = QFileDialog.getOpenFileName(self, "选择 SSH 私钥", str(Path.home() / ".ssh"))
        if filename: self.fields["key_path"].setText(filename)

    def connect_server(self):
        profile = self.save_profile()
        if not profile: return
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
        if self.auto_probe: self.probe_debounce.start(450)

    def probe_local(self, manual=False):
        if self.probe_running or self.closing: return
        try:
            host, port = self.value("proxy_host").strip(), int(self.value("proxy_port"))
            if not host or not 1 <= port <= 65535: raise ValueError()
        except ValueError:
            self.local_state = "unknown"
            self.render_status()
            if manual: self.alert("端口无效", "请填写代理地址和 1–65535 的端口")
            return
        generation = self.probe_generation
        self.probe_running = True
        self.local_state = "checking"
        self._buttons()
        self.render_status()
        def runner():
            try:
                with socket.create_connection((host, port), timeout=2): pass
                result = "up"
            except OSError:
                result = "down"
            self.emit("probe", (generation, result, manual, host, port))
        threading.Thread(target=runner, daemon=True).start()

    def copy_sync(self):
        QApplication.clipboard().setText(SYNC_COMMAND)
        self.log("同步命令已复制。首次请在远程 Bash 中执行；以后切换先按一次 Enter。")

    def show_help(self):
        self.alert("使用说明", "1. 打开本机代理软件，填写 HTTP / Mixed 端口。\n"
                   "2. 连接服务器，点击“开启代理”。\n"
                   "3. 首次在已有 Bash 终端执行“复制同步命令”提供的命令。\n"
                   "4. 之后每次切换开关，先在终端按一次 Enter。\n\n"
                   "点击右上角 × 会隐藏到系统托盘，SSH 和代理继续工作。\n"
                   "点击托盘图标显示窗口；右键图标选择“退出软件”才会断开并结束程序。\n\n"
                   "默认启用“国内镜像直连”：ModelScope、HF Mirror、清华等镜像按域名直连。\n"
                   "其他地址继续使用代理；可在“分流规则”修改名单，规则随服务器配置保存。\n"
                   "已有下载需要停止后重启；程序须支持 NO_PROXY，或使用受支持的 VS Code 网络接口。\n\n"
                   "连接后可打开左侧“镜像源管理”，选择 Python 环境检查源配置、分流与连接。\n"
                   "切换用户源先预览，再应用并备份；APT / Docker 仅提供只读检查。\n\n"
                   "使用远程 Codex 时，连接前勾选“同时配置 VS Code / Codex”。\n"
                   "开启或恢复代理后，在远程 VS Code 执行 Developer: Reload Window。\n"
                   "原代理设置会备份，正常关闭时恢复；其他设置、注释和手动改动保留。\n\n"
                   "绿色表示已连接，黄色表示处理中，红色表示失败，灰色表示未开启或未检测。\n"
                   "本机指示灯检测 TCP 端口；“测试外网”验证完整链路。\n\n"
                   "异常断线后租约最长 45 秒到期；终端在下一次提示符时恢复原设置。\n"
                   "VS Code 设置不受此租约控制；网络中断后请重新连接，点击“恢复直连”并重载窗口。\n"
                   "作用范围为已同步的当前用户 Bash 与之后启动的代理程序。\n"
                   "运行中的进程、sudo 和 Docker 需要各自配置。", info=True)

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
        if QMessageBox.question(self, "移除自动配置", "关闭代理、恢复本工具管理的 VS Code 代理设置，并移除 Bash 同步入口？\n其他配置和备份将保留。") == QMessageBox.StandardButton.Yes:
            self.work(self.bridge.uninstall, "正在移除自动配置…", "disable")

    def alert(self, title, text, info=False):
        (QMessageBox.information if info else QMessageBox.warning)(self, title, text)

    def emit(self, kind, value):
        self.events.received.emit(kind, value)

    def confirm_host(self, hostname, kind, fingerprint):
        done, response = threading.Event(), {"ok": False}
        self.emit("hostkey", (hostname, kind, fingerprint, response, done))
        while not done.wait(.2):
            if self.closing: return False
        return response["ok"]

    def work(self, fn, message, activity=""):
        if self.busy: return
        self.busy, self.activity, self.error = True, activity, ""
        self._buttons()
        self.render_status()
        self.log(message)
        def runner():
            try: fn()
            except Exception as exc:
                if isinstance(exc, paramiko.BadHostKeyException):
                    reason = "服务器指纹已变化，连接已拒绝。请先核实服务器是否更换。"
                elif isinstance(exc, paramiko.AuthenticationException):
                    reason = "SSH 登录失败，请检查用户名、密码或密钥。"
                elif isinstance(exc, paramiko.PasswordRequiredException):
                    reason = "私钥已加密，请填写密钥口令。"
                else: reason = str(exc)
                self.emit("error", (activity, reason))
            finally: self.emit("done", "")
        threading.Thread(target=runner, daemon=True).start()

    @Slot(str, object)
    def receive(self, kind, value):
        if kind == "log": self.log(value)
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
            if value == "connected": self.fields["secret"].clear()
            self.render_status()
            self._buttons()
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
            if self.closing: self.close()
        elif kind == "probe":
            generation, result, manual, host, port = value
            self.probe_running = False
            self._buttons()
            if generation == self.probe_generation:
                self.local_state = result
                self.render_status()
                if manual: self.log(f"{host}:{port} " + ("端口可达" if result == "up" else "端口不可达"))
            elif self.auto_probe: QTimer.singleShot(100, self.probe_local)
        elif kind == "hostkey":
            hostname, algorithm, fingerprint, response, done = value
            try:
                if not self.closing and not self.isVisible():
                    self.restore_from_tray()
                response["ok"] = not self.closing and QMessageBox.question(self, "确认服务器指纹",
                    f"服务器：{hostname}\n类型：{algorithm}\n\n{fingerprint}\n\n是否信任并保存此指纹？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
            finally: done.set()

    def log(self, message):
        self.log_text.appendPlainText(time.strftime("%H:%M:%S") + "   " + message)
        bar = self.log_text.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _buttons(self):
        free, offline = not self.busy and not self.closing, self.state == "disconnected"
        for field in self.fields.values(): field.setEnabled(free and offline)
        self.vscode_box.setEnabled(free and offline)
        self.routing_box.setEnabled(free and offline)
        self.relay_box.setEnabled(free and offline)
        for button in self.edit_buttons: button.setEnabled(free and offline)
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
        self.mirrors_button.setEnabled(free and self.state in ("connected", "enabled"))
        self.connect_button.setText("连接中…" if self.activity == "connect" else "连接服务器")
        self.enable_button.setText("建立中…" if self.activity == "enable" else "开启代理")
        self.exit_action.setEnabled(not self.closing)
        self.update_tray()

    def tick(self):
        if self.state == "enabled":
            def size(value): return f"{value / 1048576:.1f} MB" if value >= 1048576 else f"{value / 1024:.1f} KB"
            elapsed = max(0, int(time.monotonic() - self.bridge.started))
            self.traffic.setText(f"↑ {size(self.bridge.bytes_up)}    ↓ {size(self.bridge.bytes_down)}    {elapsed//60:02d}:{elapsed%60:02d}")
        else: self.traffic.clear()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.glass_available: self.glass_available = apply_backdrop(int(self.winId()))

    def nativeEvent(self, event_type, message):
        if os.name == "nt" and not self.isMaximized():
            import ctypes
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == 0x84:
                point = self.mapFromGlobal(QCursor.pos())
                x, y, w, h, edge = point.x(), point.y(), self.width(), self.height(), 6
                if 0 <= x < w and 0 <= y < h:
                    left, right, top, bottom = x < edge, x >= w-edge, y < edge, y >= h-edge
                    hit = 13 if top and left else 14 if top and right else 16 if bottom and left else 17 if bottom and right else 10 if left else 11 if right else 12 if top else 15 if bottom else 0
                    if hit: return True, hit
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
    app.setApplicationName("SSH Proxy Bridge")
    smoke = len(sys.argv) == 3 and sys.argv[1] == "--smoke-test"
    guard = None
    if not smoke:
        guard = InstanceGuard(APP_DIR, app)
        try:
            if not guard.acquire_or_activate():
                return
        except Exception as exc:
            QMessageBox.warning(None, "SSH Proxy Bridge", str(exc))
            return
        app.aboutToQuit.connect(guard.close)
    window = App(auto_probe=not smoke)
    if guard:
        guard.activated.connect(window.restore_from_tray)
    window.exit_completed.connect(app.quit)
    app.commitDataRequest.connect(lambda _session: window.request_exit())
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
                assert {16, 24, 32, 48, 256} <= {size.width() for size in app_icon.availableSizes()}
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
                window._tray_notified = True  # Smoke checks should not show a desktop toast.
                window.close()
                app.processEvents()
                assert not window.closing and window.tick_timer.isActive()
                if window.tray_available():
                    assert not window.isVisible()
                else:
                    assert window.isMinimized()
                window.restore_from_tray()
                assert window.isVisible() and not window.isMinimized()
                result = {"ok": True, "version": APP_VERSION, "paramiko": paramiko.__version__, "ui": "Qt",
                          "vscode_integration": True,
                          "smart_routing": True,
                          "mirror_manager": True,
                          "background_tray": True,
                          "reverse_link_logo": True,
                          "updater_ready": hasattr(window, "update_button") and hasattr(window, "show_updates"),
                          "tray_available": window.tray_available(),
                          "size": [window.width(), window.height()], "backdrop": window.glass_available,
                          "font_families": app.font().families()}
            except Exception as exc: result["error"] = str(exc)
            finally:
                report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
                window.request_exit()
        QTimer.singleShot(800, check_runtime)
    sys.exit(app.exec())


if __name__ == "__main__": main()
