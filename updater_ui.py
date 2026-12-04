"""Glass-styled Update & About dialog for SSH Proxy Bridge."""
from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout, QWidget,
)

from desktop_ui import INK, MUTED, TONES, font, label
from updater import (
    check_updates,
    download_and_verify_remote_release,
    launch_verified_installer,
    verify_local_installer,
)
from version import APP_NAME, APP_VERSION, GITHUB_REPO_SLUG, GITHUB_REPO_URL, load_build_info


class _UpdateSignals(QObject):
    checked = Signal(object, str)
    progress = Signal(object)
    verified = Signal(object, str)


def _fmt_size(num_bytes: int) -> str:
    if num_bytes >= 1048576:
        return f"{num_bytes / 1048576:.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{num_bytes} B"


class UpdateDialog(QDialog):
    """Three-step user-authorized update manager: Check -> Download & Verify -> Backup & Install."""

    def __init__(self, parent, *, app_dir: Path, current_version: str = APP_VERSION, auto_check: bool = True,
                 mock_api_url: str = "", allow_loopback_mock: bool = False):
        super().__init__(parent)
        self.app_window = parent
        self.app_dir = Path(app_dir)
        self.current_version = current_version
        self.mock_api_url = mock_api_url
        self.allow_loopback_mock = allow_loopback_mock
        self.busy = False
        self.check_result: dict | None = None
        self.verified_package: dict | None = None
        self.signals = _UpdateSignals(self)
        self.signals.checked.connect(self._on_checked)
        self.signals.progress.connect(self._on_progress)
        self.signals.verified.connect(self._on_verified)

        self.setWindowTitle(f"{APP_NAME} · 版本与更新")
        self.resize(680, 620)
        self.setMinimumSize(600, 520)
        self._build()
        if auto_check:
            self.start_check(online=True)

    def _build(self):
        info = load_build_info()
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        # Header card
        header_card = QFrame()
        header_card.setObjectName("card")
        hl = QVBoxLayout(header_card)
        hl.setContentsMargins(16, 14, 16, 14)
        hl.setSpacing(6)
        top_row = QHBoxLayout()
        title = label(f"{APP_NAME}  v{self.current_version}", 16, bold=True)
        top_row.addWidget(title)
        top_row.addStretch()
        self.repo_button = QPushButton("GitHub 仓库")
        self.repo_button.setFont(font(11))
        self.repo_button.setObjectName("ghost")
        self.repo_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.repo_button.clicked.connect(lambda: webbrowser.open(GITHUB_REPO_URL))
        top_row.addWidget(self.repo_button)
        hl.addLayout(top_row)

        meta_parts = [f"官方渠道：{GITHUB_REPO_SLUG}"]
        if info.get("gitCommit"):
            meta_parts.append(f"提交：{info['gitCommit']}")
        if info.get("buildDate"):
            meta_parts.append(f"构建：{info['buildDate']}")
        self.meta_label = label("  ·  ".join(meta_parts), 10.5, MUTED)
        self.meta_label.setWordWrap(True)
        hl.addWidget(self.meta_label)

        self.status_label = label("点击“检查更新”从 GitHub Releases 获取最新版本。", 11.5, INK)
        self.status_label.setWordWrap(True)
        hl.addWidget(self.status_label)
        root.addWidget(header_card)

        # Action row
        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.check_button = QPushButton("检查更新")
        self.check_button.setFont(font(11.5))
        self.check_button.setObjectName("primary")
        self.check_button.clicked.connect(lambda: self.start_check(online=True))
        self.download_button = QPushButton("下载并校验")
        self.download_button.setFont(font(11.5))
        self.download_button.clicked.connect(self.start_download)
        self.download_button.setEnabled(False)
        self.install_button = QPushButton("备份配置并安装更新")
        self.install_button.setFont(font(11.5))
        self.install_button.setObjectName("primary")
        self.install_button.clicked.connect(self.confirm_and_install)
        self.install_button.setEnabled(False)
        self.local_button = QPushButton("选择本地安装包")
        self.local_button.setFont(font(11.5))
        self.local_button.setObjectName("ghost")
        self.local_button.clicked.connect(self.select_local_installer)
        for btn in (self.check_button, self.download_button, self.install_button, self.local_button):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            actions.addWidget(btn)
        actions.addStretch()
        root.addLayout(actions)

        # Progress bar
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.progress_bar.setFixedHeight(14)
        root.addWidget(self.progress_bar)

        # Verification summary
        self.verify_label = label("", 10.5, MUTED)
        self.verify_label.setWordWrap(True)
        self.verify_label.setVisible(False)
        root.addWidget(self.verify_label)

        # Release notes
        root.addWidget(label("更新说明 / 校验详情", 11.5, bold=True))
        self.notes_box = QPlainTextEdit()
        self.notes_box.setFont(font(11))
        self.notes_box.setReadOnly(True)
        self.notes_box.setPlaceholderText("检查更新后将在此显示新版本的发布说明与校验摘要。")
        root.addWidget(self.notes_box, 2)

        # Local release archive / rollback
        hist_row = QHBoxLayout()
        hist_row.addWidget(label("本地已归档版本（可用于离线升级或回滚）", 11.5, bold=True))
        hist_row.addStretch()
        self.rollback_button = QPushButton("校验并安装所选版本")
        self.rollback_button.setFont(font(11))
        self.rollback_button.setObjectName("ghost")
        self.rollback_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rollback_button.clicked.connect(self.verify_selected_local_release)
        self.rollback_button.setEnabled(False)
        hist_row.addWidget(self.rollback_button)
        root.addLayout(hist_row)

        self.local_list = QListWidget()
        self.local_list.setFont(font(11))
        self.local_list.setMaximumHeight(120)
        self.local_list.currentRowChanged.connect(lambda _: self._sync_buttons())
        root.addWidget(self.local_list, 1)

        footer = QHBoxLayout()
        footer.addWidget(label("安全策略：仅允许 GitHub 官方 HTTPS 来源 + SHA-256 / SHA-512 双重校验，拒绝静默后台安装。", 10, MUTED))
        footer.addStretch()
        close_btn = QPushButton("关闭")
        close_btn.setFont(font(11))
        close_btn.setObjectName("ghost")
        close_btn.clicked.connect(self.close)
        footer.addWidget(close_btn)
        root.addLayout(footer)

    def _set_status(self, text: str, tone: str = "idle"):
        self.status_label.setText(text)
        color = INK if tone == "idle" else TONES.get(tone, INK)
        self.status_label.setStyleSheet(f"color: {color}; background: transparent; border: none;")

    def _sync_buttons(self):
        self.check_button.setEnabled(not self.busy)
        self.local_button.setEnabled(not self.busy)
        avail = (self.check_result or {}).get("availableUpdate")
        can_download = (
            not self.busy
            and isinstance(avail, dict)
            and avail.get("source") == "github"
            and bool(avail.get("isNewer"))
        )
        self.download_button.setEnabled(can_download)
        self.install_button.setEnabled(not self.busy and self.verified_package is not None)
        self.rollback_button.setEnabled(not self.busy and self.local_list.currentRow() >= 0)

    def _refresh_local_list(self, entries: list[dict]):
        self.local_list.clear()
        for entry in entries:
            tag = entry.get("tag", "")
            size_txt = _fmt_size(int(entry.get("size") or 0))
            badge = "当前版本" if entry.get("isCurrent") else ("较新版本" if entry.get("isNewer") else "可回滚旧版")
            item = QListWidgetItem(f"{tag}  ·  {entry.get('installerName', '')}  ({size_txt})  [{badge}]")
            item.setData(Qt.ItemDataRole.UserRole, entry)
            self.local_list.addItem(item)

    def start_check(self, online: bool = True):
        if self.busy:
            return
        self.busy = True
        self.verified_package = None
        self.verify_label.setVisible(False)
        self.progress_bar.setVisible(False)
        self._set_status("正在连接 GitHub Releases 检查更新…", "pending")
        self._sync_buttons()

        def worker():
            try:
                result = check_updates(
                    app_dir=self.app_dir,
                    current_version=self.current_version,
                    online=online,
                    mock_api_url=self.mock_api_url,
                    allow_loopback_mock=self.allow_loopback_mock,
                )
                self.signals.checked.emit(result, "")
            except Exception as exc:
                self.signals.checked.emit(None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_checked(self, result, error: str):
        self.busy = False
        if error or not isinstance(result, dict):
            self._set_status(f"检查更新失败：{error or '未知错误'}", "bad")
            self._sync_buttons()
            return
        self.check_result = result
        self._refresh_local_list(result.get("localReleases") or [])
        avail = result.get("availableUpdate")
        if avail and avail.get("source") == "github" and avail.get("isNewer"):
            self._set_status(result.get("remoteStatus", "发现新版本"), "good")
            notes = avail.get("releaseNotes") or "（此版本未填写发布说明）"
            extra = [
                f"最新版本：{avail.get('tag')}（{_fmt_size(int(avail.get('size') or 0))}）",
                f"安装包：{avail.get('installerName')}",
                f"SHA-256 摘要：{'已提供' if avail.get('hasSha256Sums') else '缺失'}  |  latest.yml SHA-512：{'已提供' if avail.get('hasLatestYml') else '缺失'}",
                "-" * 56,
                notes,
            ]
            self.notes_box.setPlainText("\n".join(extra))
        else:
            tone = "good" if result.get("onlineCheckOk") else "bad"
            self._set_status(result.get("remoteStatus", "已完成检查"), tone)
            remote = result.get("remoteLatest")
            if remote and remote.get("releaseNotes"):
                self.notes_box.setPlainText(remote["releaseNotes"])
            elif not self.notes_box.toPlainText().strip():
                self.notes_box.setPlainText("当前版本已是最新，无需更新。")
        self._sync_buttons()

    def start_download(self):
        avail = (self.check_result or {}).get("availableUpdate")
        if self.busy or not avail or avail.get("source") != "github":
            return
        self.busy = True
        self.verified_package = None
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self._set_status(f"正在下载 {avail.get('installerName')} 并进行完整性校验…", "pending")
        self._sync_buttons()

        def worker():
            try:
                verified = download_and_verify_remote_release(
                    release=avail,
                    app_dir=self.app_dir,
                    current_version=self.current_version,
                    allow_loopback_mock=self.allow_loopback_mock,
                    on_progress=lambda p: self.signals.progress.emit(p),
                )
                self.signals.verified.emit(verified, "")
            except Exception as exc:
                self.signals.verified.emit(None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_progress(self, info: dict):
        percent = info.get("percent")
        if percent is None:
            self.progress_bar.setRange(0, 0)
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(int(percent))

    def _on_verified(self, verified, error: str):
        self.busy = False
        self.progress_bar.setRange(0, 100)
        if error or not isinstance(verified, dict):
            self.progress_bar.setVisible(False)
            self._set_status(f"下载或校验失败：{error or '未知错误'}", "bad")
            self._sync_buttons()
            return
        self.progress_bar.setValue(100)
        self.verified_package = verified
        sha256_short = str(verified.get("sha256") or "")[:16]
        checks = []
        if verified.get("checksumMatched") is True:
            checks.append(f"SHA-256 通过 ({sha256_short}…)")
        elif verified.get("checksumMatched") is False:
            checks.append("SHA-256 不匹配")
        else:
            checks.append("未找到 SHA256SUMS.txt")
        if verified.get("sha512Matched") is True:
            checks.append("SHA-512 通过")
        elif verified.get("sha512Matched") is False:
            checks.append("SHA-512 不匹配")
        self.verify_label.setText("校验结果：" + "  ·  ".join(checks) + "\n" + str(verified.get("signatureNote") or ""))
        self.verify_label.setVisible(True)
        if verified.get("checksumMatched") is False or verified.get("sha512Matched") is False:
            self.verified_package = None
            self._set_status("安装包完整性校验未通过，已禁止安装。", "bad")
        else:
            ver_txt = verified.get("detectedVersion") or verified.get("fileName")
            self._set_status(f"已校验安装包（v{ver_txt}），请确认后点击“备份配置并安装更新”。", "good")
            if self.check_result:
                from updater import releases_dir, scan_local_releases
                self._refresh_local_list(scan_local_releases(releases_dir(self.app_dir), self.current_version))
        self._sync_buttons()

    def select_local_installer(self):
        if self.busy:
            return
        file_filter = "macOS 安装包 (*.dmg *.pkg)" if sys.platform == "darwin" else "Windows 安装包 (*.exe)"
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地安装包",
            str(self.app_dir),
            file_filter,
        )
        if not file_path:
            return
        self._verify_local_path(Path(file_path))

    def verify_selected_local_release(self):
        item = self.local_list.currentItem()
        if self.busy or not item:
            return
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, dict) or not entry.get("installerPath"):
            return
        self._verify_local_path(Path(entry["installerPath"]))

    def _verify_local_path(self, path: Path):
        self.busy = True
        self.verified_package = None
        self._set_status(f"正在校验本地安装包 {path.name}…", "pending")
        self._sync_buttons()

        def worker():
            try:
                verified = verify_local_installer(path)
                self.signals.verified.emit(verified, "")
            except Exception as exc:
                self.signals.verified.emit(None, str(exc))

        threading.Thread(target=worker, daemon=True).start()

    def confirm_and_install(self):
        pkg = self.verified_package
        if self.busy or not pkg:
            return
        target_ver = pkg.get("detectedVersion") or "未知版本"
        prompt = (
            f"准备安装：{pkg.get('fileName')}\n"
            f"目标版本：v{target_ver}（当前 v{self.current_version}）\n"
            f"SHA-256：{pkg.get('sha256')}\n\n"
            "继续后将自动备份当前配置（profiles.json 与 known_hosts），\n"
            "启动安装程序，并关闭正在运行的 SSH Proxy Bridge 以便完成覆盖升级。\n\n"
            "是否立即开始安装？"
        )
        if QMessageBox.question(
            self,
            "确认备份并安装更新",
            prompt,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        ) != QMessageBox.StandardButton.Yes:
            return
        rollback_path = ""
        for entry in (self.check_result or {}).get("localReleases") or []:
            if entry.get("isCurrent") and entry.get("installerPath"):
                rollback_path = str(entry["installerPath"])
                break
        try:
            tx = launch_verified_installer(
                pkg["path"],
                current_version=self.current_version,
                target_version=str(target_ver),
                app_dir=self.app_dir,
                rollback_installer_path=rollback_path,
            )
        except Exception as exc:
            QMessageBox.warning(self, "启动安装程序失败", str(exc))
            return
        if self.app_window and hasattr(self.app_window, "log"):
            self.app_window.log(f"已备份配置至 {tx.get('backupDir')} 并启动安装程序，软件即将退出以完成升级。")
        self.accept()
        if self.app_window and hasattr(self.app_window, "request_exit"):
            self.app_window.request_exit()
