import socket
import time
import os

import pytest
from PySide6.QtGui import QTextLayout
from PySide6.QtWidgets import QApplication, QLabel, QFileDialog, QMessageBox

from app import App
from bridge import Profile, ProfileStore
from desktop_ui import font
from ui_state import connection_status


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    app.setFont(font())
    return app


@pytest.fixture
def window(qt, tmp_path):
    store = ProfileStore(tmp_path)
    profile = Profile(name="测试服务器", host="192.0.2.10", username="alice").validate()
    store.save([profile])
    view = App(store=store, auto_probe=False)
    view.alert = lambda *_args, **_kwargs: None
    view.show()
    qt.processEvents()
    yield view
    view.busy = False
    view.request_exit()
    qt.processEvents()


def test_no_green_without_an_observed_connection():
    assert [s.tone for s in connection_status()] == ["idle", "idle", "idle"]
    assert [s.tone for s in connection_status("connected", local="down")] == ["good", "idle", "bad"]
    assert [s.tone for s in connection_status("enabled", local="up")] == ["good", "good", "good"]
    assert connection_status(activity="connect")[0].tone == "pending"
    assert connection_status(error="connect")[0].tone == "bad"
    assert connection_status("connected", error="enable")[1].tone == "bad"


def test_delete_button_cancel_confirm_and_empty_list(window, monkeypatch):
    assert window.delete_button.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.No)
    window.delete_button.click()
    assert len(window.store.load()) == 1
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    window.delete_button.click()
    assert window.store.load() == []
    assert window.profile_list.count() == 0 and window.profile_count.text() == "0"
    assert not window.delete_button.isEnabled() and not window.delete_action.isEnabled()
    assert window.value("host") == ""


def test_delete_failure_preserves_list_and_selection(window, monkeypatch):
    original = window.profile_id
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Yes)
    def fail_save(_): raise OSError("disk full")
    monkeypatch.setattr(window.store, "save", fail_save)
    window.delete_profile()
    assert window.profile_id == original and window.profile_list.count() == 1
    assert len(window.store.load()) == 1


def test_profile_selection_enables_delete_but_connection_blocks_it(window, monkeypatch):
    window.new_profile()
    assert not window.delete_button.isEnabled()
    window.profile_list.setCurrentRow(0)
    assert window.delete_button.isEnabled()
    window.receive("state", "connected")
    assert not window.delete_button.isEnabled()
    window.delete_profile()
    assert len(window.store.load()) == 1


def test_repeated_import_skips_existing_and_internal_duplicates(window, monkeypatch, tmp_path):
    config = tmp_path / "config"
    config.write_text("Host saved\n HostName 192.0.2.10\n User alice\n"
                      "Host new alias\n HostName 192.0.2.20\n User alice\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(config), ""))
    original = window.profiles[0]
    window.import_profiles()
    assert len(window.profiles) == 2 and window.profiles[0] == original
    selected = window.profile_id
    window.import_profiles()
    assert len(window.store.load()) == 2 and window.profile_id == selected
    assert window.profile_count.text() == "2"
    assert "新增 0 个服务器，跳过 3 个重复配置" in window.log_text.toPlainText()


def test_automatic_remote_port_updates_form_route_and_saved_profile(window):
    profile_id = window.profile_id
    window.receive("remote_port", (profile_id, 24567))
    assert window.value("remote_port") == "24567"
    assert "24567" in window.tunnel_node.address.text()
    assert window.profiles[0].remote_port == 24567
    assert window.store.load()[0].remote_port == 24567
    assert window.value("proxy_port") == "7890"


def test_automatic_port_save_failure_keeps_working_port_visible(window, monkeypatch):
    def fail_save(_): raise OSError("disk full")
    monkeypatch.setattr(window.store, "save", fail_save)
    window.receive("remote_port", (window.profile_id, 24567))
    assert window.value("remote_port") == "24567"
    assert window.profiles[0].remote_port == 17890
    assert "端口未能保存" in window.log_text.toPlainText()


def test_existing_profiles_and_button_lifecycle(window):
    assert window.profile_list.count() == 1
    assert window.value("name") == "测试服务器"
    assert window.connect_button.isEnabled()
    assert not window.enable_button.isEnabled()
    assert window.routing_box.isChecked()
    window.direct_domains = '.modelscope.cn,.hf-mirror.com'
    window.routing_box.setChecked(False)
    window.vscode_box.setChecked(True)
    assert window.save_profile().vscode_proxy
    assert window.store.load()[0].vscode_proxy
    saved = window.store.load()[0]
    assert not saved.smart_routing and saved.direct_domains == '.modelscope.cn,.hf-mirror.com'
    window.receive("state", "connected")
    assert window.server_node.lamp.tone == "good"
    assert window.tunnel_node.lamp.tone == "idle"
    assert not window.fields["host"].isEnabled()
    assert not window.vscode_box.isEnabled()
    assert not window.routing_box.isEnabled() and not window.routing_button.isEnabled()
    assert window.enable_button.isEnabled()
    window.receive("state", "enabled")
    assert window.tunnel_node.lamp.tone == "good"
    assert window.disable_button.isEnabled()
    window.receive("state", "disconnected")
    assert window.tunnel_node.lamp.tone == "idle"
    assert window.fields["host"].isEnabled()


def test_reconnecting_state_is_visible_and_can_be_cancelled(window):
    window.receive("state", "reconnecting")
    assert window.server_node.lamp.tone == "pending"
    assert window.tunnel_node.lamp.tone == "pending"
    assert window.badge_text.text() == "自动重连中"
    assert window.disconnect_button.isEnabled()
    assert not window.fields["host"].isEnabled()
    assert not window.connect_button.isEnabled()
    assert not window.disable_button.isEnabled()
    assert not window.test_button.isEnabled()
    assert not window.mirrors_button.isEnabled()
    assert "自动重连中" in window.tray.toolTip()


@pytest.mark.skipif(os.name != 'nt', reason='Windows taskbar system window styles')
def test_native_taskbar_styles_and_minimize_restore(window, qt):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = ctypes.c_ssize_t
    hwnd = int(window.winId())
    style = user32.GetWindowLongW(hwnd, -16)
    assert style & 0x00020000  # WS_MINIMIZEBOX
    assert style & 0x00010000  # WS_MAXIMIZEBOX
    assert style & 0x00080000  # WS_SYSMENU
    # Exercise the native system-command path, not the custom '-' Qt button.
    window.state = 'enabled'
    user32.SendMessageW(hwnd, 0x0112, 0xF020, 0)  # WM_SYSCOMMAND / SC_MINIMIZE
    qt.processEvents()
    assert window.isMinimized() and window.state == 'enabled' and not window.closing
    user32.SendMessageW(hwnd, 0x0112, 0xF120, 0)  # SC_RESTORE
    qt.processEvents()
    assert not window.isMinimized() and window.state == 'enabled' and not window.closing


def test_local_lamp_probes_real_tcp_port_and_ignores_old_results(window, qt):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        window.fields["proxy_port"].setText(str(port))
        window.probe_local()
        deadline = time.monotonic() + 4
        while window.probe_running and time.monotonic() < deadline:
            qt.processEvents(); time.sleep(.01)
        assert window.local_state == "up"
        assert window.proxy_node.lamp.tone == "good"
    window.probe_local()
    deadline = time.monotonic() + 4
    while window.probe_running and time.monotonic() < deadline:
        qt.processEvents(); time.sleep(.01)
    assert window.local_state == "down"
    assert window.proxy_node.lamp.tone == "bad"
    generation = window.probe_generation
    window.fields["proxy_port"].setText(str(port + 1))
    window.receive("probe", (generation, "up", False, "127.0.0.1", port))
    assert window.local_state == "unknown"


def test_mixed_script_uses_requested_fonts(qt):
    layout = QTextLayout("中文 ABC 123", font(12))
    layout.beginLayout()
    line = layout.createLine()
    line.setLineWidth(1000)
    layout.endLayout()
    families = {run.rawFont().familyName() for run in layout.glyphRuns()}
    assert "Times New Roman" in families
    assert "SimSun" in families or "宋体" in families


@pytest.mark.parametrize("size", [(1040, 660), (1240, 880)])
def test_main_controls_remain_visible_at_small_window(window, qt, size):
    window.resize(*size)
    qt.processEvents()
    for control in [
        window.connect_button,
        window.disable_button,
        window.sync_button,
        window.log_text,
        window.speed_up_label,
        window.speed_down_label,
        window.sparkline,
        window.ssh_card_title,
        window.proxy_card_title,
    ]:
        rect = control.rect()
        top = control.mapTo(window, rect.topLeft())
        bottom = control.mapTo(window, rect.bottomRight())
        assert window.rect().contains(top) and window.rect().contains(bottom)
    assert not any("WINDOWS  →" in item.text() for item in window.findChildren(QLabel))
    window.open_settings(1)
    qt.processEvents()
    assert window.vscode_box.isVisible() and window.routing_box.isVisible() and window.relay_box.isVisible()
    window.show_dashboard()
    qt.processEvents()
