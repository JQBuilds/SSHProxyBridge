"""Tests for v1.2.0: auto-start, settings store, themes, i18n, live speed telemetry, and macOS updater."""
from __future__ import annotations

import plistlib
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from app import App
from autostart import get_autostart_enabled, launch_command_args, set_autostart_enabled
from bridge import Profile, ProfileStore
from settings_store import AppSettings, SettingsStore
from updater import _pick_installer_asset, _pick_metadata_assets


def test_settings_store_roundtrip_and_validation(tmp_path):
    store = SettingsStore(tmp_path)
    assert store.load() == AppSettings(language="zh_CN", theme="light", auto_start=False)
    store.save(AppSettings(language="en_US", theme="dark", auto_start=True))
    loaded = store.load()
    assert loaded.language == "en_US" and loaded.theme == "dark" and loaded.auto_start is True

    # Invalid values fall back safely
    store.path.write_text('{"language":"xx","theme":"neon","auto_start":1}', encoding="utf-8")
    fallback = store.load()
    assert fallback.language == "zh_CN" and fallback.theme == "light" and fallback.auto_start is True


def test_macos_launch_agent_plist_lifecycle(tmp_path):
    agents_dir = tmp_path / "LaunchAgents"
    assert get_autostart_enabled(platform_name="darwin", launch_agents_dir=agents_dir) is False

    set_autostart_enabled(
        True,
        platform_name="darwin",
        executable="/Applications/SSH Proxy Bridge.app/Contents/MacOS/SSH Proxy Bridge",
        launch_agents_dir=agents_dir,
    )
    plist_file = agents_dir / "com.jqbuilds.sshproxybridge.plist"
    assert plist_file.is_file()
    data = plistlib.loads(plist_file.read_bytes())
    assert data["Label"] == "com.jqbuilds.sshproxybridge"
    assert data["RunAtLoad"] is True
    assert "--minimized" in data["ProgramArguments"]
    assert get_autostart_enabled(platform_name="darwin", launch_agents_dir=agents_dir) is True

    set_autostart_enabled(False, platform_name="darwin", launch_agents_dir=agents_dir)
    assert not plist_file.exists()
    assert get_autostart_enabled(platform_name="darwin", launch_agents_dir=agents_dir) is False
    assert "--minimized" in launch_command_args()


def test_settings_center_language_theme_autostart_and_policy_pills(tmp_path):
    qt = QApplication.instance() or QApplication([])
    store = ProfileStore(tmp_path)
    store.save([Profile(name="Lab", host="192.0.2.5", username="alice").validate()])
    settings_store = SettingsStore(tmp_path)
    win = App(store=store, settings_store=settings_store, auto_probe=False)
    win.show()
    qt.processEvents()
    try:
        # Dashboard policy pills reflect default profile (routing=True, relay=True, vscode=False)
        assert win.policy_pill_routing.isVisible()
        assert win.policy_pill_relay.isVisible()
        assert not win.policy_pill_vscode.isVisible()

        # Open Settings Center -> Tab 0 (General & Look)
        win.open_settings(0)
        qt.processEvents()
        assert win.pages.currentIndex() == 1 and win.settings_stack.currentIndex() == 0

        # Toggle auto-start (persists to isolated tmp_path settings.json without touching host registry)
        win.autostart_box.setChecked(True)
        qt.processEvents()
        assert settings_store.load().auto_start is True

        # Switch to Dark theme
        win.theme_box.setCurrentIndex(1)
        qt.processEvents()
        assert win.active_theme == "dark"
        assert settings_store.load().theme == "dark"
        assert win.sparkline.theme_name == "dark"

        # Switch to English language live
        win.language_box.setCurrentIndex(1)
        qt.processEvents()
        assert settings_store.load().language == "en_US"
        assert win.dashboard_title.text() == "Remote Proxy"
        assert win.connect_button.text() == "Connect SSH"
        assert win.settings_title_label.text() == "Settings"

        # Switch to Proxy tab and toggle VS Code integration -> Dashboard pill updates
        win.open_settings(1)
        win.vscode_box.setChecked(True)
        qt.processEvents()
        win.show_dashboard()
        qt.processEvents()
        assert win.pages.currentIndex() == 0
        assert win.policy_pill_vscode.isVisible()

        # Switch to Mirror Manager tab inside Settings
        win.open_settings(2)
        qt.processEvents()
        assert win.mirrors_button.isVisible() and not win.mirrors_button.isEnabled()
    finally:
        win.request_exit()
        qt.processEvents()


def test_live_throughput_telemetry_and_sparkline(tmp_path):
    qt = QApplication.instance() or QApplication([])
    win = App(store=ProfileStore(tmp_path), settings_store=SettingsStore(tmp_path), auto_probe=False)
    try:
        win.bridge.started = time.monotonic() - 12
        win.bridge.relay_active = True
        win.bridge.tunnel_port = 41235
        win.bridge.active_relays = 3
        win.receive("state", "enabled")
        assert "41235" in win.mode_pill.text()

        # Simulate 512 KB upload and 2 MB download in 1 second
        win._last_tick_ts = time.monotonic() - 1.0
        win.bridge.bytes_up = 512 * 1024
        win.bridge.bytes_down = 2 * 1024 * 1024
        win.tick()
        assert "KB/s" in win.speed_up_label.text() or "MB/s" in win.speed_up_label.text()
        assert "MB/s" in win.speed_down_label.text()
        assert "3" in win.streams_label.text()
        assert win.sparkline.down_samples[-1] > 1024 * 1024
        assert win.sparkline.up_samples[-1] > 256 * 1024
    finally:
        win.request_exit()
        qt.processEvents()


def test_macos_updater_asset_matching():
    assets = [
        {"name": "SSHProxyBridge-Setup-1.2.0-x64.exe", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/SSHProxyBridge-Setup-1.2.0-x64.exe"},
        {"name": "SSHProxyBridge-1.2.0-macOS-arm64.dmg", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/SSHProxyBridge-1.2.0-macOS-arm64.dmg"},
        {"name": "SSHProxyBridge-1.2.0-macOS-x64.dmg", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/SSHProxyBridge-1.2.0-macOS-x64.dmg"},
        {"name": "SHA256SUMS.txt", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/SHA256SUMS.txt"},
        {"name": "SHA256SUMS-macos-arm64.txt", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/SHA256SUMS-macos-arm64.txt"},
        {"name": "latest-mac-arm64.yml", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/latest-mac-arm64.yml"},
        {"name": "latest.yml", "browser_download_url": "https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.2.0/latest.yml"},
    ]
    arm_asset = _pick_installer_asset(assets, platform_name="darwin", machine="arm64")
    assert arm_asset["name"] == "SSHProxyBridge-1.2.0-macOS-arm64.dmg"
    sha, yml = _pick_metadata_assets(assets, arm_asset["name"], platform_name="darwin")
    assert sha["name"] == "SHA256SUMS-macos-arm64.txt"
    assert yml["name"] == "latest-mac-arm64.yml"

    intel_asset = _pick_installer_asset(assets, platform_name="darwin", machine="x86_64")
    assert intel_asset["name"] == "SSHProxyBridge-1.2.0-macOS-x64.dmg"

    win_asset = _pick_installer_asset(assets, platform_name="win32", machine="AMD64")
    assert win_asset["name"] == "SSHProxyBridge-Setup-1.2.0-x64.exe"
