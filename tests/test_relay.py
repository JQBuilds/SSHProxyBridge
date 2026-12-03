"""Tests for fixed-port loopback relay, dynamic tunnel rotation, and Bridge integration."""
from __future__ import annotations

import socket
import socketserver
import threading
import time
from contextlib import nullcontext
from unittest.mock import patch

import pytest

from bridge import Bridge, Profile
from remote_relay import RelayServer, read_active_tunnel_port
from test_remote_files import Client, SFTP


class _EchoHandler(socketserver.BaseRequestHandler):
    tag = b""

    def handle(self):
        try:
            while True:
                data = self.request.recv(65536)
                if not data:
                    break
                self.request.sendall(self.tag + data)
        except OSError:
            pass


def _start_tagged_server(tag: bytes):
    handler = type("TaggedEcho", (_EchoHandler,), {"tag": tag})
    srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _roundtrip(port: int, payload: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=3) as sock:
        try:
            sock.sendall(payload)
            sock.shutdown(socket.SHUT_WR)
        except OSError:
            return b""
        out = bytearray()
        try:
            while chunk := sock.recv(65536):
                out.extend(chunk)
        except OSError:
            pass
        return bytes(out)


def test_relay_routes_seamlessly_across_tunnel_port_rotations_and_lease_expiry(tmp_path):
    tunnel_a = _start_tagged_server(b"A:")
    tunnel_b = _start_tagged_server(b"B:")
    relay = RelayServer(0, base_dir=tmp_path)
    stable_port = relay.bind()
    thread = threading.Thread(target=relay.serve_forever, kwargs={"write_pid": False}, daemon=True)
    thread.start()
    try:
        tunnel_file = tmp_path / "tunnel"
        future = int(time.time()) + 60

        # Active tunnel A
        tunnel_file.write_text(f"tok1 {tunnel_a.server_address[1]} {future}\n", encoding="utf-8")
        assert read_active_tunnel_port(stable_port, tunnel_file) == tunnel_a.server_address[1]
        assert _roundtrip(stable_port, b"hello") == b"A:hello"

        # Tunnel rotates to B without restarting client or changing stable_port!
        tunnel_file.write_text(f"tok2 {tunnel_b.server_address[1]} {future}\n", encoding="utf-8")
        assert _roundtrip(stable_port, b"world") == b"B:world"

        # Anti-loop guard rejects forwarding back to listen_port
        tunnel_file.write_text(f"tok2 {stable_port} {future}\n", encoding="utf-8")
        assert read_active_tunnel_port(stable_port, tunnel_file) is None
        assert _roundtrip(stable_port, b"loop") == b""

        # Expired lease stops forwarding cleanly
        tunnel_file.write_text(f"tok2 {tunnel_b.server_address[1]} 1\n", encoding="utf-8")
        assert read_active_tunnel_port(stable_port, tunnel_file) is None
        assert _roundtrip(stable_port, b"expired") == b""
    finally:
        relay.stop()
        thread.join(timeout=2)
        tunnel_a.shutdown()
        tunnel_a.server_close()
        tunnel_b.shutdown()
        tunnel_b.server_close()


def test_bridge_stable_relay_keeps_remote_port_fixed_and_passes_tunnel_port(tmp_path, monkeypatch):
    home = "/home/alice"
    base = home + "/.config/ssh-proxy-bridge"
    fs = SFTP({home + "/.bashrc": b"export PATH=$PATH\n"})
    bridge = Bridge(lambda *_: None, lambda *_: False, tmp_path)
    bridge.client = Client(fs)
    bridge.remote_base = base
    bridge.profile = Profile(host="server", username="alice", remote_port=17890, stable_relay=True)

    forward_requests = []
    canceled_ports = []
    control_calls = []

    class FakeTransport:
        def request_port_forward(self, addr, port, handler=None):
            forward_requests.append((addr, port))
            return 41235 if port == 0 else port

        def cancel_port_forward(self, addr, port):
            canceled_ports.append((addr, port))

    bridge.client.get_transport = lambda: FakeTransport()

    def fake_command(script, timeout=15):
        if "command -v python3" in script:
            return "OK"
        if "relay.py" in script and "ensure 17890" in script:
            return "OK 9999"
        if "control.sh" in script:
            control_calls.append(script)
            return ""
        if "/proc/net/tcp" in script:
            return f"0100007F:{41235:04X}"
        return ""

    bridge.command = fake_command
    monkeypatch.setattr("bridge.socket.create_connection", lambda *_a, **_kw: nullcontext())
    with patch.object(Bridge, "connected", property(lambda _: True)):
        bridge.enable()
        assert bridge.enabled and bridge.relay_active
        assert bridge.profile.remote_port == 17890  # Fixed entry port never drifts!
        assert bridge.tunnel_port == 41235
        assert forward_requests == [("127.0.0.1", 0)]
        assert base + "/relay.py" in fs.files
        assert any("17890" in cmd and "41235" in cmd for cmd in control_calls)

        bridge.disable()
        assert not bridge.enabled and not bridge.relay_active
        assert canceled_ports == [("127.0.0.1", 41235)]


def test_bridge_stable_relay_falls_back_gracefully_when_port_in_use(tmp_path, monkeypatch):
    home = "/home/alice"
    base = home + "/.config/ssh-proxy-bridge"
    fs = SFTP({home + "/.bashrc": b""})
    logs = []
    bridge = Bridge(lambda kind, val: logs.append((kind, val)), lambda *_: False, tmp_path)
    bridge.client = Client(fs)
    bridge.remote_base = base
    bridge.profile = Profile(host="server", username="alice", remote_port=17890, stable_relay=True)

    forward_requests = []
    canceled_ports = []

    class FakeTransport:
        def request_port_forward(self, addr, port, handler=None):
            forward_requests.append(port)
            return 42000 if port == 0 else port

        def cancel_port_forward(self, addr, port):
            canceled_ports.append(port)

    bridge.client.get_transport = lambda: FakeTransport()

    def fake_command(script, timeout=15):
        if "command -v python3" in script:
            return "OK"
        if "relay.py" in script and "ensure" in script:
            return "FALLBACK:port_in_use"
        if "/proc/net/tcp" in script:
            return f"0100007F:{42000:04X}\n0100007F:{17890:04X}"
        return ""

    bridge.command = fake_command
    monkeypatch.setattr("bridge.socket.create_connection", lambda *_a, **_kw: nullcontext())
    with patch.object(Bridge, "connected", property(lambda _: True)):
        bridge.enable()
        assert bridge.enabled and not bridge.relay_active
        assert bridge.tunnel_port == 17890
        assert forward_requests == [0, 17890]
        assert canceled_ports == [42000]
        assert any("回退为直连隧道模式" in str(v) for k, v in logs if k == "log")
        bridge.disable()
