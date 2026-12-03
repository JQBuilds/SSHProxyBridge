"""Regression coverage for transient failures, reconnects and lease starvation."""
import socket
import threading
import time

import paramiko
import pytest

import bridge as module
from bridge import Bridge, Profile, tuned_transport
from test_tunnel import Server, tunnel, free_port


class FastEvent(threading.Event):
    def wait(self, timeout=None):
        return super().wait(min(timeout or .01, .01))


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.005)
    assert predicate()


def test_one_channel_timeout_preserves_tunnel_even_with_local_proxy_off(tunnel):
    bridge, _ = tunnel
    bridge.profile = Profile(proxy_port=free_port())  # No local listener.
    bridge.enabled = bridge.forwarding = True
    bridge.stop = FastEvent()
    events, refreshes = [], []
    bridge.emit = lambda *event: events.append(event)
    def refresh(operation):
        refreshes.append(operation)
        if len(refreshes) == 1:
            raise paramiko.SSHException("Timeout opening channel.")
    bridge._control = refresh
    monitor = threading.Thread(target=bridge._monitor, daemon=True)
    monitor.start()
    wait_until(lambda: len(refreshes) >= 3)
    bridge.stop.set()
    monitor.join(1)
    assert bridge.connected and bridge.enabled and bridge.forwarding
    assert not any(event == ("state", "disconnected") for event in events)
    assert any("继续使用现有隧道" in str(value) for _, value in events)


def test_external_check_does_not_block_lease_refresh(tunnel):
    bridge, _ = tunnel
    bridge.profile = Profile()
    bridge.enabled = True
    bridge.stop = FastEvent()
    entered, release, refreshed = threading.Event(), threading.Event(), threading.Event()
    def command(script, **kwargs):
        assert "--head" in script
        entered.set()
        assert release.wait(2)
        return "HTTP 200"
    bridge.command = command
    bridge._control = lambda operation: refreshed.set() if operation == "refresh" else None
    check = threading.Thread(target=bridge.test_proxy)
    check.start()
    assert entered.wait(1)
    monitor = threading.Thread(target=bridge._monitor, daemon=True)
    monitor.start()
    try:
        assert refreshed.wait(1), "External check starved the lease heartbeat"
    finally:
        release.set()
        bridge.stop.set()
        check.join(1)
        monitor.join(1)
        bridge.command = lambda *_: ""


def test_reconnect_uses_new_ssh_transport_and_restores_reverse_transfer(tunnel):
    bridge, server = tunnel
    key = paramiko.RSAKey.generate(2048)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0)); listener.listen(); listener.settimeout(.2)
    replacement = Server()
    accepted = threading.Event()
    def accept():
        incoming, _ = listener.accept()
        replacement.transport = paramiko.Transport(incoming)
        replacement.transport.add_server_key(key)
        replacement.transport.start_server(server=replacement)
        accepted.set()
    threading.Thread(target=accept, daemon=True).start()
    local = socket.socket()
    local.bind(("127.0.0.1", 0)); local.listen()
    def echo():
        # enable() performs a TCP preflight, then the actual forwarded request.
        for _ in range(2):
            peer, _ = local.accept()
            with peer:
                while data := peer.recv(65536):
                    peer.sendall(data)
    threading.Thread(target=echo, daemon=True).start()
    bridge.profile = Profile(host="localhost", username="test", remote_port=free_port(),
                             proxy_port=local.getsockname()[1])
    bridge._secret = "test-only"
    bridge.stop = FastEvent()
    bridge.enabled = bridge.forwarding = True
    events = []
    bridge.emit = lambda *event: events.append(event)
    old_client, owner = bridge.client, bridge.token
    def reopen():
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # disposable local server
        client.connect("127.0.0.1", listener.getsockname()[1], username="test",
                       password=bridge._secret, allow_agent=False, look_for_keys=False,
                       transport_factory=tuned_transport)
        bridge.client = client
    bridge._open_connection = reopen
    server.transport.close()  # Real transport loss.
    monitor = threading.Thread(target=bridge._monitor, daemon=True)
    monitor.start()
    try:
        wait_until(lambda: ("state", "enabled") in events and not bridge.reconnecting)
        assert accepted.wait(1)
        assert bridge.connected and bridge.enabled and not bridge.reconnecting
        assert bridge.client is not old_client and bridge.token == owner
        assert ("state", "reconnecting") in events
        assert bridge.client.get_transport().local_cipher == "aes128-gcm@openssh.com"
        payload = b"restored tunnel" * 200
        with socket.create_connection(("127.0.0.1", bridge.profile.remote_port), timeout=2) as peer:
            peer.sendall(payload)
            received = bytearray()
            while len(received) < len(payload):
                received.extend(peer.recv(65536))
        assert received == payload
        bridge.disconnect()
        assert bridge._secret == "" and not bridge.reconnecting
        monitor.join(1)
    finally:
        bridge.disconnect()
        if replacement.transport:
            replacement.transport.close()
        for endpoint in replacement.listeners.values():
            endpoint.close()
        listener.close(); local.close()


@pytest.mark.parametrize("permanent", [False, True])
def test_reconnect_backoff_exhaustion_and_auth_failure_forget_secret(tmp_path, permanent):
    events, attempts = [], []
    bridge = Bridge(lambda *event: events.append(event), lambda *_: False, tmp_path)
    bridge.profile = Profile()
    bridge._secret = "memory-only"
    bridge.stop = FastEvent()
    bridge.reconnecting = True
    def reopen():
        attempts.append(1)
        raise paramiko.AuthenticationException("denied") if permanent else OSError("offline")
    bridge._open_connection = reopen
    assert not bridge._recover(bridge.stop, True)
    assert len(attempts) == (1 if permanent else len(module.RECONNECT_DELAYS))
    assert bridge._secret == "" and bridge.stop.is_set() and not bridge.reconnecting
    assert events[-2] == ("state", "disconnected")


def test_manual_disconnect_cancels_reconnect_backoff(tmp_path):
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge._secret = "memory-only"
    bridge.reconnecting = True
    stopped = bridge.stop
    monitor = threading.Thread(target=bridge._recover, args=(stopped, True))
    monitor.start()
    bridge.disconnect()
    monitor.join(.5)
    assert not monitor.is_alive()
    assert bridge._secret == "" and not bridge.reconnecting


def test_three_heartbeat_failures_trigger_recovery_of_enabled_proxy(tunnel):
    bridge, _ = tunnel
    bridge.profile = Profile()
    bridge.enabled = True
    bridge.stop = FastEvent()
    failures, recoveries = [], []
    def refresh(_):
        failures.append(1)
        raise TimeoutError("busy server")
    bridge._control = refresh
    def recover(event, restore_proxy):
        recoveries.append(restore_proxy)
        event.set()
        return False
    bridge._recover = recover
    monitor = threading.Thread(target=bridge._monitor, daemon=True)
    monitor.start()
    monitor.join(1)
    assert len(failures) == 3 and recoveries == [True]
    assert not bridge.connected and not bridge.enabled


def test_other_session_releasing_ownership_does_not_reclaim_proxy(tunnel):
    bridge, _ = tunnel
    bridge.profile = Profile()
    bridge.enabled = True
    bridge.stop = FastEvent()
    def refresh(_):
        raise RuntimeError("Proxy ownership was released by another session")
    bridge._control = refresh
    bridge._recover = lambda *_: pytest.fail("Must not reclaim another session")
    monitor = threading.Thread(target=bridge._monitor, daemon=True)
    monitor.start()
    monitor.join(1)
    assert bridge.stop.is_set() and not bridge.connected and not bridge.enabled


def test_unanswered_forward_request_has_deadline(tunnel, monkeypatch):
    bridge, server = tunnel
    monkeypatch.setattr(module, "FORWARD_TIMEOUT", .15)
    def stall(*_):
        time.sleep(.6)
        return False
    monkeypatch.setattr(server, "check_port_forward_request", stall)
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0)); local.listen()
        bridge.profile = Profile(proxy_port=local.getsockname()[1])
        start = time.monotonic()
        with pytest.raises(TimeoutError, match="隧道操作超时"):
            bridge.enable()
        assert time.monotonic() - start < .5
        assert not bridge.enabled and not bridge.forwarding


@pytest.mark.parametrize("stall_request", [False, True])
def test_command_deadline_includes_unanswered_exec_request(tmp_path, stall_request):
    class StalledServer(paramiko.ServerInterface):
        def check_auth_password(self, *_): return paramiko.AUTH_SUCCESSFUL
        def check_channel_request(self, *_): return paramiko.OPEN_SUCCEEDED
        def check_channel_exec_request(self, channel, command):
            if stall_request:
                time.sleep(.6)  # No exec acknowledgment before client deadline.
            return True  # No stdout or exit status either.
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0)); listener.listen()
    server = None
    key = paramiko.RSAKey.generate(2048)
    def accept():
        nonlocal server
        incoming, _ = listener.accept()
        server = paramiko.Transport(incoming)
        server.add_server_key(key)
        server.start_server(server=StalledServer())
    threading.Thread(target=accept, daemon=True).start()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect("127.0.0.1", listener.getsockname()[1], username="test", password="test")
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = client
    try:
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            bridge.command(":", timeout=.15)
        assert time.monotonic() - start < .5
    finally:
        client.close()
        if server: server.close()
        listener.close()
