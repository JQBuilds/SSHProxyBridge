"""Local A/B benchmark of the previous and current encrypted reverse tunnel.

Uses only disposable localhost SSH servers, with no saved server credentials.
Run with .venv-desktop/Scripts/python.exe tools/benchmark_transport.py
"""
import importlib.util
import json
from pathlib import Path
import socket
import statistics
import sys
import threading
import time

import paramiko

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import bridge
from test_tunnel import Server, free_port

SIZE = 64 * 1024 * 1024
BLOCK = bytes(range(256)) * 1024
KEY = paramiko.RSAKey.generate(2048)


def measure(module, optimized):
    local = socket.socket()
    local.bind(("127.0.0.1", 0)); local.listen()
    ssh = socket.socket()
    ssh.bind(("127.0.0.1", 0)); ssh.listen()
    server = Server()
    stop = threading.Event()
    def accept_ssh():
        incoming, _ = ssh.accept()
        server.transport = paramiko.Transport(incoming)
        server.transport.add_server_key(KEY)
        server.transport.start_server(server=server)
    threading.Thread(target=accept_ssh, daemon=True).start()
    def serve(peer):
        with peer:
            mode = peer.recv(1)
            if mode == b"D":
                for _ in range(SIZE // len(BLOCK)):
                    peer.sendall(BLOCK)
            elif mode == b"U":
                received = 0
                while received < SIZE:
                    data = peer.recv(256 * 1024)
                    if not data: return
                    received += len(data)
                peer.sendall(b"OK")
            elif mode == b"E":
                while data := peer.recv(1):
                    peer.sendall(data)
            # Preserve TCP EOF in both directions instead of resetting a peer
            # which is still finishing its write side.
            peer.shutdown(socket.SHUT_WR)
            while peer.recv(65536):
                pass
    def accept_local():
        while not stop.is_set():
            try:
                peer, _ = local.accept()
            except OSError:
                return
            threading.Thread(target=serve, args=(peer,), daemon=True).start()
    threading.Thread(target=accept_local, daemon=True).start()
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    kwargs = {"transport_factory": bridge.tuned_transport} if optimized else {}
    client.connect("127.0.0.1", ssh.getsockname()[1], username="test", password="test-only",
                   allow_agent=False, look_for_keys=False, **kwargs)
    tunnel = module.Bridge(lambda *_: None, lambda *_: False, ROOT / "artifacts")
    tunnel.client = client
    tunnel.profile = module.Profile(host="localhost", username="test",
                                   proxy_port=local.getsockname()[1], remote_port=free_port())
    tunnel._install = lambda: None
    tunnel._control = lambda *_: None
    tunnel._verify_loopback_listener = lambda: None
    tunnel.command = lambda *_: ""
    try:
        tunnel.enable()
        down, up, latency = [], [], []
        for _ in range(5):
            with socket.create_connection(("127.0.0.1", tunnel.profile.remote_port), timeout=20) as peer:
                start = time.perf_counter()
                peer.sendall(b"D")
                received = 0
                while received < SIZE:
                    data = peer.recv(256 * 1024)
                    assert data
                    # Verify byte content as well as transfer size.
                    assert data == (BLOCK + BLOCK)[received % 256:received % 256 + len(data)]
                    received += len(data)
                down.append(SIZE / (time.perf_counter() - start) / 1048576)
            with socket.create_connection(("127.0.0.1", tunnel.profile.remote_port), timeout=20) as peer:
                start = time.perf_counter()
                peer.sendall(b"U")
                for _ in range(SIZE // len(BLOCK)):
                    peer.sendall(BLOCK)
                response = bytearray()
                while len(response) < 2:
                    data = peer.recv(2 - len(response))
                    assert data
                    response.extend(data)
                assert response == b"OK"
                up.append(SIZE / (time.perf_counter() - start) / 1048576)
        with socket.create_connection(("127.0.0.1", tunnel.profile.remote_port), timeout=5) as peer:
            peer.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            peer.sendall(b"E")
            for _ in range(20):
                start = time.perf_counter()
                peer.sendall(b"x")
                assert peer.recv(1) == b"x"
                latency.append((time.perf_counter() - start) * 1000)
        return dict(cipher=client.get_transport().local_cipher,
                    download_mib_s=round(statistics.median(down), 2),
                    upload_mib_s=round(statistics.median(up), 2),
                    echo_rtt_ms=round(statistics.median(latency), 2),
                    download_runs=down, upload_runs=up)
    finally:
        tunnel.disconnect()
        stop.set()
        local.close(); ssh.close()
        server.transport.close()
        for listener in list(server.listeners.values()): listener.close()


if __name__ == "__main__":
    paramiko.util.log_to_file(str(ROOT / "artifacts/transport-benchmark-debug.log"))
    spec = importlib.util.spec_from_file_location("bridge_before", ROOT / "artifacts/bridge-before-stability.py")
    previous = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = previous
    spec.loader.exec_module(previous)
    result = dict(scope="localhost encrypted SSH reverse tunnel; not WAN or proxy exit speed",
                  bytes_per_run=SIZE, runs=5,
                  before=measure(previous, False), after=measure(bridge, True))
    (ROOT / "artifacts/transport-benchmark.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
