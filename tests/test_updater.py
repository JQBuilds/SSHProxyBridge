"""Tests for verified GitHub Releases updater, rollback, backup, and UpdateDialog."""
from __future__ import annotations

import base64
import hashlib
import http.server
import json
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from app import App
from bridge import Profile, ProfileStore
from updater import (
    assert_trusted_url,
    backup_user_config,
    check_updates,
    compare_semver,
    compute_file_hashes,
    download_and_verify_remote_release,
    evaluate_startup_transaction,
    launch_verified_installer,
    parse_checksum_content,
    parse_latest_yml,
    parse_semver,
    read_update_transaction,
    scan_local_releases,
    verify_local_installer,
)
from updater_ui import UpdateDialog


def _start_mock_release_server(payload_bytes: bytes, *, version: str = "1.1.0", tamper_sha256: bool = False):
    sha256 = hashlib.sha256(payload_bytes).hexdigest().lower()
    sha512 = base64.b64encode(hashlib.sha512(payload_bytes).digest()).decode("ascii")
    installer_name = f"SSHProxyBridge-Setup-{version}-x64.exe"
    checksum_hex = ("0" * 64) if tamper_sha256 else sha256
    sums_text = f"{checksum_hex}  {installer_name}\n"
    yml_text = (
        f"version: {version}\n"
        f"files:\n"
        f"  - url: {installer_name}\n"
        f"    sha512: {sha512}\n"
        f"    size: {len(payload_bytes)}\n"
        f"path: {installer_name}\n"
        f"sha512: {sha512}\n"
        f"releaseDate: '2026-12-03T12:00:00Z'\n"
    )

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            return

        def do_GET(self):
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            if self.path == "/releases":
                body = json.dumps([
                    {
                        "tag_name": f"v{version}",
                        "draft": False,
                        "prerelease": False,
                        "published_at": "2026-12-03T12:00:00Z",
                        "html_url": f"{base}/tag/v{version}",
                        "body": f"# Release v{version}\n- Improved tunnel stability.",
                        "assets": [
                            {"name": installer_name, "size": len(payload_bytes), "browser_download_url": f"{base}/download/{installer_name}"},
                            {"name": "SHA256SUMS.txt", "size": len(sums_text), "browser_download_url": f"{base}/download/SHA256SUMS.txt"},
                            {"name": "latest.yml", "size": len(yml_text), "browser_download_url": f"{base}/download/latest.yml"},
                        ],
                    }
                ]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == f"/download/{installer_name}":
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(len(payload_bytes)))
                self.end_headers()
                self.wfile.write(payload_bytes)
            elif self.path == "/download/SHA256SUMS.txt":
                data = sums_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif self.path == "/download/latest.yml":
                data = yml_text.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self.send_response(404)
                self.end_headers()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}/releases"


def test_semver_and_url_allowlist():
    assert parse_semver("v1.2.3")["normalized"] == "1.2.3"
    assert parse_semver("invalid") is None
    assert compare_semver("1.1.0", "1.0.0") == 1
    assert compare_semver("1.0.0", "1.0.0") == 0
    assert compare_semver("1.0.0-rc.1", "1.0.0") == -1

    assert_trusted_url("https://api.github.com/repos/JQBuilds/SSHProxyBridge/releases", must_match_repo_prefix=True)
    assert_trusted_url("https://github.com/JQBuilds/SSHProxyBridge/releases/download/v1.0.0/SSHProxyBridge-Setup-1.0.0-x64.exe", must_match_repo_prefix=True)

    with pytest.raises(ValueError):
        assert_trusted_url("http://github.com/JQBuilds/SSHProxyBridge/releases")
    with pytest.raises(ValueError):
        assert_trusted_url("https://evil.example.com/JQBuilds/SSHProxyBridge/releases")
    with pytest.raises(ValueError):
        assert_trusted_url("https://github.com/OtherUser/SSHProxyBridge/releases", must_match_repo_prefix=True)
    with pytest.raises(ValueError):
        assert_trusted_url("https://user:pass@github.com/JQBuilds/SSHProxyBridge/releases")


def test_parsers_and_local_verification(tmp_path):
    exe = tmp_path / "SSHProxyBridge-Setup-1.0.0-x64.exe"
    exe.write_bytes(b"MZ-fake-installer-content" * 100)
    hashes = compute_file_hashes(exe)
    (tmp_path / "SHA256SUMS.txt").write_text(f"{hashes['sha256']}  {exe.name}\n", encoding="utf-8")
    yml = f"version: 1.0.0\npath: {exe.name}\nsha512: {hashes['sha512']}\nsize: {hashes['size']}\n"
    (tmp_path / "latest.yml").write_text(yml, encoding="utf-8")

    assert parse_checksum_content((tmp_path / "SHA256SUMS.txt").read_text(encoding="utf-8"), exe.name) == hashes["sha256"]
    assert parse_checksum_content("\ufeff" + f"{hashes['sha256']}  {exe.name}\n", exe.name) == hashes["sha256"]
    parsed_yml = parse_latest_yml("\ufeff" + yml)
    assert parsed_yml["version"] == "1.0.0" and parsed_yml["sha512"] == hashes["sha512"]

    verified = verify_local_installer(exe)
    assert verified["checksumMatched"] is True
    assert verified["sha512Matched"] is True
    assert verified["detectedVersion"] == "1.0.0"


def test_remote_check_download_archive_backup_and_transaction(tmp_path):
    payload = b"MZ-verified-update-installer-binary" * 512
    server, api_url = _start_mock_release_server(payload, version="1.2.0")
    try:
        # Seed user config so backup is tested
        store = ProfileStore(tmp_path)
        store.save([Profile(name="测试服", host="192.0.2.1", username="alice").validate()])
        (tmp_path / "known_hosts").write_text("192.0.2.1 ssh-ed25519 AAAA\n", encoding="utf-8")

        res = check_updates(app_dir=tmp_path, current_version="1.0.0", online=True, mock_api_url=api_url, allow_loopback_mock=True)
        assert res["onlineCheckOk"] is True
        assert res["availableUpdate"]["version"] == "1.2.0"
        assert res["availableUpdate"]["hasSha256Sums"] is True
        assert res["availableUpdate"]["hasLatestYml"] is True

        progress_events = []
        verified = download_and_verify_remote_release(
            release=res["availableUpdate"],
            app_dir=tmp_path,
            current_version="1.0.0",
            allow_loopback_mock=True,
            on_progress=progress_events.append,
        )
        assert verified["checksumMatched"] is True
        assert verified["sha512Matched"] is True
        assert Path(verified["path"]).is_file()
        assert progress_events and progress_events[-1]["percent"] == 100

        local_list = scan_local_releases(tmp_path / "releases", "1.0.0")
        assert len(local_list) == 1 and local_list[0]["version"] == "1.2.0" and local_list[0]["isNewer"] is True

        launched = []
        tx = launch_verified_installer(
            verified["path"],
            current_version="1.0.0",
            target_version="1.2.0",
            app_dir=tmp_path,
            launcher=launched.append,
        )
        assert launched == [Path(verified["path"]).resolve()]
        assert tx["status"] == "installing"
        assert (Path(tx["backupDir"]) / "profiles.json").is_file()
        assert (Path(tx["backupDir"]) / "known_hosts").is_file()

        # Startup check on failure (still 1.0.0)
        failed = evaluate_startup_transaction(tmp_path, current_version="1.0.0")
        assert failed["status"] == "failed"

        # Reset and verify completion on 1.2.0
        tx2 = launch_verified_installer(
            verified["path"],
            current_version="1.0.0",
            target_version="1.2.0",
            app_dir=tmp_path,
            launcher=lambda _p: None,
        )
        assert tx2["status"] == "installing"
        done = evaluate_startup_transaction(tmp_path, current_version="1.2.0")
        assert done["status"] == "completed"
        assert read_update_transaction(tmp_path)["status"] == "completed"
    finally:
        server.shutdown()
        server.server_close()


def test_tampered_download_is_rejected_and_deleted(tmp_path):
    payload = b"MZ-tampered-binary" * 128
    server, api_url = _start_mock_release_server(payload, version="1.3.0", tamper_sha256=True)
    try:
        res = check_updates(app_dir=tmp_path, current_version="1.0.0", online=True, mock_api_url=api_url, allow_loopback_mock=True)
        with pytest.raises(ValueError, match="SHA-256"):
            download_and_verify_remote_release(
                release=res["availableUpdate"],
                app_dir=tmp_path,
                current_version="1.0.0",
                allow_loopback_mock=True,
            )
        assert not (tmp_path / "releases" / "v1.3.0").exists()
        assert not (tmp_path / "temp" / "updates" / "v1.3.0").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_update_dialog_end_to_end_check_and_download(tmp_path):
    qt = QApplication.instance() or QApplication([])
    payload = b"MZ-ui-test-installer" * 200
    server, api_url = _start_mock_release_server(payload, version="1.1.0")
    parent = App(store=ProfileStore(tmp_path), auto_probe=False)
    try:
        dlg = UpdateDialog(
            parent,
            app_dir=tmp_path,
            current_version="1.0.0",
            auto_check=True,
            mock_api_url=api_url,
            allow_loopback_mock=True,
        )
        dlg.show()
        deadline = time.monotonic() + 5
        while (dlg.busy or dlg.check_result is None) and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(0.02)
        assert not dlg.busy and dlg.download_button.isEnabled()
        assert "1.1.0" in dlg.status_label.text()

        dlg.download_button.click()
        deadline = time.monotonic() + 5
        while (dlg.busy or dlg.verified_package is None) and time.monotonic() < deadline:
            qt.processEvents()
            time.sleep(0.02)
        assert not dlg.busy and dlg.install_button.isEnabled()
        assert "SHA-256 通过" in dlg.verify_label.text()
        dlg.close()
    finally:
        parent.request_exit()
        qt.processEvents()
        server.shutdown()
        server.server_close()
