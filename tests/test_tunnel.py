"""A real SSH handshake and reverse-forwarded TCP transfer over localhost."""
import socket
import threading
import time

import paramiko
import pytest

from bridge import Bridge, Profile


class Server(paramiko.ServerInterface):
    def __init__(self):
        self.transport = None
        self.listeners = {}

    def check_auth_password(self, username, password):
        return paramiko.AUTH_SUCCESSFUL if password == "test-only" else paramiko.AUTH_FAILED

    def get_allowed_auths(self, username):
        return "password"

    def check_port_forward_request(self, address, port):
        assert address == "127.0.0.1"
        listener = socket.socket()
        try:
            listener.bind((address, port))
        except OSError:
            listener.close()
            return False
        port = listener.getsockname()[1]
        listener.listen()
        listener.settimeout(.2)
        self.listeners[port] = listener
        def accept():
            while port in self.listeners:
                try:
                    incoming, origin = listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    return
                def relay(connection, peer):
                    try:
                        channel = self.transport.open_forwarded_tcpip_channel(peer, (address, port))
                        def push():
                            try:
                                while data := connection.recv(65536): channel.sendall(data)
                                channel.shutdown_write()
                            except (OSError, EOFError): pass
                        thread = threading.Thread(target=push, daemon=True)
                        thread.start()
                        while data := channel.recv(65536): connection.sendall(data)
                        # EOF from the SSH sender closes only TCP's write side.
                        # Closing while push() is blocked in recv() resets TCP
                        # on Windows and can truncate large completed transfers.
                        connection.shutdown(socket.SHUT_WR)
                        thread.join(timeout=5)
                    except (OSError, EOFError, paramiko.SSHException):
                        pass
                    finally:
                        connection.close()
                        if "channel" in locals(): channel.close()
                threading.Thread(target=relay, args=(incoming, origin), daemon=True).start()
        threading.Thread(target=accept, daemon=True).start()
        return port

    def cancel_port_forward_request(self, address, port):
        listener = self.listeners.pop(port, None)
        if listener: listener.close()


@pytest.fixture
def tunnel(tmp_path):
    ssh_listener = socket.socket()
    ssh_listener.bind(("127.0.0.1", 0))
    ssh_listener.listen()
    server = Server()
    ready = threading.Event()
    def accept_ssh():
        incoming, _ = ssh_listener.accept()
        transport = paramiko.Transport(incoming)
        transport.add_server_key(paramiko.RSAKey.generate(2048))
        server.transport = transport
        transport.start_server(server=server)
        ready.set()
    thread = threading.Thread(target=accept_ssh, daemon=True)
    thread.start()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())  # disposable test server only
    client.connect("127.0.0.1", port=ssh_listener.getsockname()[1], username="test", password="test-only", look_for_keys=False, allow_agent=False)
    assert ready.wait(3)
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = client
    # Control-plane scripts are verified independently in test_shell.py.
    bridge._install = lambda: None
    bridge._control = lambda *_: None
    bridge._verify_loopback_listener = lambda: None
    bridge.command = lambda *_: ""
    yield bridge, server
    bridge.disconnect()
    for listener in list(server.listeners.values()): listener.close()
    server.transport.close()
    ssh_listener.close()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.parametrize("conflict", [False, True])
def test_reverse_forward_binary_transfer_and_disable(tunnel, conflict):
    bridge, server = tunnel
    local = socket.socket()
    local.bind(("127.0.0.1", 0))
    local.listen()
    stop = threading.Event()
    def echo():
        while not stop.is_set():
            try:
                peer, _ = local.accept()
            except OSError: break
            def serve(connection):
                try:
                    while data := connection.recv(65536): connection.sendall(data)
                except OSError: pass
                finally: connection.close()
            threading.Thread(target=serve, args=(peer,), daemon=True).start()
    threading.Thread(target=echo, daemon=True).start()
    remote_port = free_port()
    bridge.profile = Profile(host="localhost", username="test", proxy_port=local.getsockname()[1], remote_port=remote_port)
    occupied = None
    if conflict:
        occupied = socket.socket()
        occupied.bind(("127.0.0.1", remote_port)); occupied.listen()
        bridge.command = lambda *_, **__: f"0100007F:{remote_port:04X}"
    events, ports = [], []
    bridge.emit = lambda *args: events.append(args)
    bridge._control = lambda operation: ports.append((operation, bridge.profile.remote_port))
    try:
        bridge.enable()
        assert bridge.enabled
        if conflict:
            assert bridge.profile.remote_port != remote_port
            assert ("remote_port", (bridge.profile.id, bridge.profile.remote_port)) in events
            assert ports == [("on", bridge.profile.remote_port)]
            assert occupied.getsockname()[1] == remote_port
        remote_port = bridge.profile.remote_port
        payload = bytes(range(256)) * 2000
        with socket.create_connection(("127.0.0.1", remote_port), timeout=5) as peer:
            peer.sendall(payload)
            received = bytearray()
            while len(received) < len(payload): received.extend(peer.recv(65536))
        assert bytes(received) == payload
        assert bridge.bytes_up == len(payload)
        assert bridge.bytes_down == len(payload)
        bridge.disable()
        assert not bridge.enabled
        assert not bridge.streams
        deadline = time.monotonic() + 2
        while remote_port in server.listeners and time.monotonic() < deadline: time.sleep(.01)
        assert remote_port not in server.listeners
        with pytest.raises(OSError): socket.create_connection(("127.0.0.1", remote_port), timeout=.3)
    finally:
        stop.set()
        local.close()
        if occupied: occupied.close()


def test_occupied_remote_port_and_dynamic_request_denied_rolls_back(tunnel, monkeypatch):
    bridge, server = tunnel
    original_check = server.check_port_forward_request
    requests = []
    def check(address, port):
        requests.append(port)
        return original_check(address, port) if port else False
    monkeypatch.setattr(server, "check_port_forward_request", check)
    changes = []
    bridge._install = lambda: changes.append("install")
    bridge._control = lambda *args: changes.append(args)
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0)); local.listen()
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0)); occupied.listen()
            bridge.profile = Profile(host="localhost", username="test", proxy_port=local.getsockname()[1], remote_port=occupied.getsockname()[1])
            bridge.command = lambda *_, **__: f"0100007F:{bridge.profile.remote_port:04X}"
            with pytest.raises(paramiko.SSHException, match="已有监听") as error:
                bridge.enable()
            assert str(bridge.profile.remote_port) in str(error.value)
            assert "17891" in str(error.value)
            assert str(error.value.__cause__) == "TCP forwarding request denied"
            assert "自动分配" in str(error.value)
            assert requests == [occupied.getsockname()[1], 0]
            assert not bridge.enabled
            assert not bridge.forwarding
            assert bridge.connected
            assert not changes


@pytest.mark.parametrize("failure", ["verify", "install", "vscode"])
def test_fallback_failure_cancels_allocated_port_and_restores_profile(tunnel, failure):
    bridge, server = tunnel
    events, allocated, controls = [], [], []
    bridge.emit = lambda *args: events.append(args)
    def verify():
        allocated.append(bridge.profile.remote_port)
        if failure == "verify": raise RuntimeError("fallback failed")
    bridge._verify_loopback_listener = verify
    def install():
        if failure == "install": raise RuntimeError("fallback failed")
    bridge._install = install
    bridge._control = lambda operation: controls.append((operation, bridge.profile.remote_port))
    def vscode():
        raise RuntimeError("fallback failed")
    bridge._configure_vscode = vscode
    bridge._restore_vscode = lambda: None
    with socket.socket() as local, socket.socket() as occupied:
        local.bind(("127.0.0.1", 0)); local.listen()
        occupied.bind(("127.0.0.1", 0)); occupied.listen()
        requested = occupied.getsockname()[1]
        bridge.profile = Profile(host="localhost", username="test", proxy_port=local.getsockname()[1],
                                 remote_port=requested, vscode_proxy=failure == "vscode")
        bridge.command = lambda *_, **__: f"0100007F:{requested:04X}"
        with pytest.raises(RuntimeError, match="fallback failed"):
            bridge.enable()
    assert bridge.profile.remote_port == requested
    assert allocated and allocated[0] != requested
    assert not bridge.enabled and not bridge.forwarding
    assert not any(kind == "remote_port" for kind, _ in events)
    if failure == "vscode":
        assert controls == [("on", allocated[0]), ("off", allocated[0])]
    deadline = time.monotonic() + 2
    while server.listeners and time.monotonic() < deadline: time.sleep(.01)
    assert not server.listeners


@pytest.mark.parametrize("diagnostic, expected", [
    ("", "未检测到"),
    (TimeoutError("probe timed out"), "未能读取"),
])
def test_server_policy_denial_has_actionable_message(tunnel, monkeypatch, diagnostic, expected):
    bridge, server = tunnel
    monkeypatch.setattr(server, "check_port_forward_request", lambda *_: False)
    changes = []
    bridge._install = lambda: changes.append("install")
    bridge._control = lambda *args: changes.append(args)
    def command(*args, **kwargs):
        assert kwargs["timeout"] == 5
        if isinstance(diagnostic, Exception):
            raise diagnostic
        return diagnostic
    bridge.command = command
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0)); local.listen()
        bridge.profile = Profile(host="localhost", username="test", proxy_port=local.getsockname()[1])
        with pytest.raises(paramiko.SSHException, match=expected) as error:
            bridge.enable()
    assert "AllowTcpForwarding" in str(error.value)
    assert "本机代理端口保持" in str(error.value)
    assert not bridge.enabled and not bridge.forwarding
    assert not changes and not server.listeners
    assert bridge.connected


def test_install_failure_releases_new_forward(tunnel):
    bridge, server = tunnel
    def fail_install():
        raise RuntimeError("install failed")
    bridge._install = fail_install
    with socket.socket() as local:
        local.bind(("127.0.0.1", 0)); local.listen()
        port = free_port()
        bridge.profile = Profile(host="localhost", username="test", proxy_port=local.getsockname()[1], remote_port=port)
        with pytest.raises(RuntimeError, match="install failed"):
            bridge.enable()
    assert not bridge.enabled and not bridge.forwarding
    deadline = time.monotonic() + 2
    while port in server.listeners and time.monotonic() < deadline:
        time.sleep(.01)
    assert port not in server.listeners


def test_listener_diagnostic_filters_by_port(tmp_path):
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.profile = Profile(remote_port=17890)
    bridge.command = lambda *_, **__: "0100007F:45E2\n00000000:0016\n00000000000000000000000001000000:45E2"
    assert bridge._listener_addresses() == ["0100007F", "00000000000000000000000001000000"]


def test_disconnected_forward_does_not_suggest_policy_change(tmp_path):
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.profile = Profile()
    assert "连接已中断" in bridge._forwarding_denied_reason()
