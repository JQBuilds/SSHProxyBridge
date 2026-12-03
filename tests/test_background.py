import socket
import socketserver
import threading
import time

from PySide6.QtWidgets import QSystemTrayIcon

from bridge import Profile
from test_desktop import qt, window
from test_tunnel import free_port, tunnel


def test_close_hides_and_tray_click_restores_without_shutdown(window, qt, monkeypatch):
    monkeypatch.setattr(window, 'tray_available', lambda: True)
    notices = []
    monkeypatch.setattr(window, 'notify_tray', lambda *args: notices.append(args))
    window.receive('state', 'enabled')
    assert not window.tray.icon().isNull()
    window.close()
    qt.processEvents()
    assert not window.isVisible() and not window.closing and not window._exit_finished
    assert window.state == 'enabled' and window.tick_timer.isActive()
    assert '代理开启' in window.tray.toolTip()
    window.tray.activated.emit(QSystemTrayIcon.ActivationReason.Trigger)
    qt.processEvents()
    assert window.isVisible() and not window.isMinimized()
    window.close()
    assert len(notices) == 1  # Closing repeatedly does not spam notifications.


def test_no_tray_falls_back_to_minimize_without_disconnecting(window, qt, monkeypatch):
    monkeypatch.setattr(window, 'tray_available', lambda: False)
    window.close()
    qt.processEvents()
    assert window.isVisible() and window.isMinimized()
    assert not window.closing and window.tick_timer.isActive()


def test_exit_while_busy_waits_for_completion_and_cleans_tray(window, qt, monkeypatch):
    monkeypatch.setattr(window, 'tray_available', lambda: True)
    monkeypatch.setattr(window, 'notify_tray', lambda *_: None)
    window.busy = True
    window.close()
    assert not window.closing  # The X button always means background work.
    window.tray_exit_action.trigger()
    assert window.closing and not window._exit_finished
    window.receive('done', '')
    qt.processEvents()
    assert window._exit_finished and not window.tray.isVisible()
    assert not window.tick_timer.isActive() and not window.probe_timer.isActive()


def test_background_errors_notify_without_opening_modal_dialog(window, monkeypatch):
    monkeypatch.setattr(window, 'tray_available', lambda: True)
    notices, alerts = [], []
    monkeypatch.setattr(window, 'notify_tray', lambda *args: notices.append(args))
    monkeypatch.setattr(window, 'alert', lambda *args: alerts.append(args))
    window.close()
    window.receive('error', ('test', 'example network error'))
    assert not alerts and notices[-1][0] == '操作未完成'
    assert 'example network error' in window.log_text.toPlainText()


def test_real_reverse_tunnel_stays_usable_after_window_close(window, qt, tunnel, monkeypatch):
    bridge, server = tunnel
    class Echo(socketserver.BaseRequestHandler):
        def handle(self):
            try:
                while True:
                    data = self.request.recv(65536)
                    if not data: break
                    self.request.sendall(data)
            except OSError:
                pass
    local = socketserver.ThreadingTCPServer(('127.0.0.1', 0), Echo)
    local.daemon_threads = True
    threading.Thread(target=local.serve_forever, daemon=True).start()
    remote_port = free_port()
    window.bridge = bridge
    bridge.emit = window.emit
    bridge.profile = Profile(host='localhost', username='test', proxy_port=local.server_address[1], remote_port=remote_port)
    class FastEvent(threading.Event):
        def wait(self, timeout=None):
            return super().wait(min(timeout or .05, .05))
    bridge.stop = FastEvent()
    refreshes = []
    bridge._control = lambda operation: refreshes.append(operation)
    monkeypatch.setattr(window, 'tray_available', lambda: True)
    monkeypatch.setattr(window, 'notify_tray', lambda *_: None)
    try:
        bridge.enable()
        bridge.monitor = threading.Thread(target=bridge._monitor, daemon=True)
        bridge.monitor.start()
        window.close()
        qt.processEvents()
        assert bridge.connected and bridge.enabled and not window.isVisible()
        payload = b'background tunnel check' * 4000
        with socket.create_connection(('127.0.0.1', remote_port), timeout=5) as peer:
            peer.sendall(payload)
            received = bytearray()
            while len(received) < len(payload):
                chunk = peer.recv(65536)
                if not chunk: break
                received.extend(chunk)
        assert received == payload
        deadline = time.monotonic() + 2
        while refreshes.count('refresh') < 2 and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        assert refreshes.count('refresh') >= 2 and not bridge.stop.is_set()
        window.tray_exit_action.trigger()
        deadline = time.monotonic() + 5
        while not window._exit_finished and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(.01)
        assert window._exit_finished and not bridge.connected and not bridge.enabled
        assert not bridge.streams and not window.tray.isVisible()
    finally:
        local.shutdown()
        local.server_close()
