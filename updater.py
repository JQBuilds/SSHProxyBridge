"""Verified GitHub Releases updater, local release archive, backup, and rollback."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from bridge import APP_DIR
from version import (
    APP_NAME,
    APP_VERSION,
    GITHUB_OWNER,
    GITHUB_REPO,
    GITHUB_REPO_SLUG,
    GITHUB_REPO_URL,
    GITHUB_RELEASES_API,
)

ALLOWED_HTTPS_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
})

INSTALLER_NAME_RE = re.compile(r"^SSHProxyBridge-Setup-.*-x64\.exe$", re.IGNORECASE)
MAC_INSTALLER_RE = re.compile(r"^SSHProxyBridge-.*-macOS-.*\.dmg$", re.IGNORECASE)
SEMVER_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?$")
CHECKSUM_LINE_RE = re.compile(r"^([a-fA-F0-9]{64})\s+\*?(.+)$")


def _platform_installer_re(platform_name: str | None = None) -> re.Pattern[str]:
    plat = platform_name or sys.platform
    return MAC_INSTALLER_RE if plat == "darwin" else INSTALLER_NAME_RE


def _pick_installer_asset(assets: list[dict], platform_name: str | None = None, machine: str | None = None) -> dict | None:
    plat = platform_name or sys.platform
    arch = (machine or platform.machine() or "").lower()
    pattern = _platform_installer_re(plat)
    matches = [
        a for a in assets
        if isinstance(a, dict) and isinstance(a.get("name"), str) and pattern.match(a["name"])
    ]
    if not matches:
        return None
    if plat == "darwin" and len(matches) > 1:
        want = "arm64" if "arm" in arch or "aarch64" in arch else "x64"
        for item in matches:
            if want in item["name"].lower():
                return item
    return matches[0]


def _pick_metadata_assets(assets: list[dict], installer_name: str, platform_name: str | None = None) -> tuple[dict | None, dict | None]:
    plat = platform_name or sys.platform
    if plat == "darwin":
        arch_tag = "arm64" if "arm64" in installer_name.lower() else ("x64" if "x64" in installer_name.lower() else "")
        sha_candidates = [f"SHA256SUMS-macos-{arch_tag}.txt", "SHA256SUMS-macos.txt", "SHA256SUMS.txt"] if arch_tag else ["SHA256SUMS-macos.txt", "SHA256SUMS.txt"]
        yml_candidates = [f"latest-mac-{arch_tag}.yml", "latest-mac.yml"] if arch_tag else ["latest-mac.yml"]
    else:
        sha_candidates = ["SHA256SUMS.txt"]
        yml_candidates = ["latest.yml"]
    sha_asset = next((a for name in sha_candidates for a in assets if isinstance(a, dict) and a.get("name") == name), None)
    yml_asset = next((a for name in yml_candidates for a in assets if isinstance(a, dict) and a.get("name") == name), None)
    return sha_asset, yml_asset


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def releases_dir(app_dir: Path = APP_DIR) -> Path:
    return Path(app_dir) / "releases"


def backups_dir(app_dir: Path = APP_DIR) -> Path:
    return Path(app_dir) / "backups"


def temp_updates_dir(app_dir: Path = APP_DIR) -> Path:
    return Path(app_dir) / "temp" / "updates"


def parse_semver(raw: object) -> dict | None:
    match = SEMVER_RE.match(str(raw or "").strip())
    if not match:
        return None
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    pre = match.group(4) or ""
    normalized = f"{major}.{minor}.{patch}{'-' + pre if pre else ''}"
    return {
        "major": major,
        "minor": minor,
        "patch": patch,
        "pre": pre,
        "normalized": normalized,
    }


def compare_semver(a_raw: object, b_raw: object) -> int:
    a, b = parse_semver(a_raw), parse_semver(b_raw)
    if not a or not b:
        return 0
    for key in ("major", "minor", "patch"):
        if a[key] != b[key]:
            return 1 if a[key] > b[key] else -1
    if a["pre"] == b["pre"]:
        return 0
    if not a["pre"]:
        return 1
    if not b["pre"]:
        return -1
    return 1 if a["pre"] > b["pre"] else -1


def assert_trusted_url(
    raw_url: str,
    *,
    must_match_repo_prefix: bool = False,
    allow_loopback_mock: bool = False,
) -> urllib.parse.ParseResult:
    try:
        parsed = urllib.parse.urlparse(str(raw_url or ""))
    except Exception as exc:
        raise ValueError("更新源 URL 格式无效。") from exc
    if not parsed.scheme or not parsed.netloc:
        raise ValueError("更新源 URL 格式无效。")
    if parsed.username or parsed.password:
        raise ValueError("拒绝包含内嵌凭据的更新 URL。")
    host = (parsed.hostname or "").lower()
    if allow_loopback_mock and parsed.scheme == "http" and host == "127.0.0.1":
        return parsed
    if parsed.scheme != "https":
        raise ValueError(f"拒绝非 HTTPS 更新连接：{parsed.scheme}")
    if host not in ALLOWED_HTTPS_HOSTS:
        raise ValueError(f"拒绝不受信任的更新域名：{host}")
    if must_match_repo_prefix:
        path_lower = (parsed.path or "").lower()
        expected_repo = f"/{GITHUB_REPO_SLUG.lower()}/"
        expected_api = f"/repos/{GITHUB_REPO_SLUG.lower()}/"
        if host == "github.com" and not path_lower.startswith(expected_repo):
            raise ValueError(f"更新资产路径不属于官方仓库 {GITHUB_REPO_SLUG}。")
        if host == "api.github.com" and not path_lower.startswith(expected_api):
            raise ValueError(f"更新 API 路径不属于官方仓库 {GITHUB_REPO_SLUG}。")
    return parsed


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _open_trusted(
    raw_url: str,
    *,
    headers: dict[str, str],
    timeout: float,
    allow_loopback_mock: bool = False,
    must_match_repo_prefix: bool = False,
    redirects_left: int = 6,
):
    parsed = assert_trusted_url(
        raw_url,
        must_match_repo_prefix=must_match_repo_prefix,
        allow_loopback_mock=allow_loopback_mock,
    )
    opener = urllib.request.build_opener(_NoRedirect())
    req = urllib.request.Request(raw_url, headers=headers, method="GET")
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as err:
        if err.code in (301, 302, 303, 307, 308):
            location = err.headers.get("Location", "")
            err.close()
            if not location:
                raise RuntimeError(f"远程更新服务器返回无效重定向（HTTP {err.code}）。") from None
            if redirects_left <= 0:
                raise RuntimeError("更新请求重定向次数过多。") from None
            next_url = urllib.parse.urljoin(raw_url, location)
            return _open_trusted(
                next_url,
                headers=headers,
                timeout=timeout,
                allow_loopback_mock=allow_loopback_mock,
                must_match_repo_prefix=False,
                redirects_left=redirects_left - 1,
            )
        code = err.code
        err.close()
        raise RuntimeError(f"远程更新服务器返回 HTTP {code}") from None
    except urllib.error.URLError as err:
        raise RuntimeError(f"无法连接远程更新源：{err.reason}") from None


def fetch_trusted_bytes(
    raw_url: str,
    *,
    current_version: str = APP_VERSION,
    max_bytes: int = 1024 * 1024,
    allow_loopback_mock: bool = False,
    must_match_repo_prefix: bool = False,
) -> bytes:
    parsed = assert_trusted_url(
        raw_url,
        must_match_repo_prefix=must_match_repo_prefix,
        allow_loopback_mock=allow_loopback_mock,
    )
    accept = "application/vnd.github+json" if (parsed.hostname or "").lower() == "api.github.com" else "*/*"
    headers = {
        "User-Agent": f"SSHProxyBridge/{current_version}",
        "Accept": accept,
    }
    with _open_trusted(
        raw_url,
        headers=headers,
        timeout=15,
        allow_loopback_mock=allow_loopback_mock,
        must_match_repo_prefix=must_match_repo_prefix,
    ) as resp:
        data = bytearray()
        while True:
            chunk = resp.read(65536)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > max_bytes:
                raise RuntimeError("响应体积超出安全上限。")
        return bytes(data)


def download_trusted_file(
    raw_url: str,
    dest_file: Path,
    *,
    current_version: str = APP_VERSION,
    max_bytes: int = 300 * 1024 * 1024,
    allow_loopback_mock: bool = False,
    must_match_repo_prefix: bool = False,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    headers = {
        "User-Agent": f"SSHProxyBridge/{current_version}",
        "Accept": "application/octet-stream, */*",
    }
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    transferred = 0
    total = 0
    last_report = 0.0
    try:
        with _open_trusted(
            raw_url,
            headers=headers,
            timeout=30,
            allow_loopback_mock=allow_loopback_mock,
            must_match_repo_prefix=must_match_repo_prefix,
        ) as resp:
            raw_len = resp.headers.get("Content-Length")
            total = int(raw_len) if raw_len and raw_len.isdigit() else 0
            with dest_file.open("wb") as out:
                while True:
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    transferred += len(chunk)
                    if transferred > max_bytes:
                        raise RuntimeError("下载文件超出大小上限（300 MB）。")
                    out.write(chunk)
                    now = time.monotonic()
                    if on_progress and (now - last_report >= 0.15 or (total and transferred >= total)):
                        last_report = now
                        percent = min(100, round(transferred * 100 / total)) if total > 0 else None
                        try:
                            on_progress({"transferred": transferred, "total": total, "percent": percent})
                        except Exception:
                            pass
    except Exception:
        dest_file.unlink(missing_ok=True)
        raise
    if on_progress:
        try:
            on_progress({"transferred": transferred, "total": total or transferred, "percent": 100})
        except Exception:
            pass
    return {"transferred": transferred, "total": total or transferred}


def compute_file_hashes(file_path: Path | str) -> dict:
    h256 = hashlib.sha256()
    h512 = hashlib.sha512()
    size = 0
    with Path(file_path).open("rb") as fh:
        while True:
            chunk = fh.read(256 * 1024)
            if not chunk:
                break
            size += len(chunk)
            h256.update(chunk)
            h512.update(chunk)
    return {
        "size": size,
        "sha256": h256.hexdigest().lower(),
        "sha512": base64.b64encode(h512.digest()).decode("ascii"),
    }


def parse_checksum_content(content: str, target_file_name: str) -> str | None:
    if not isinstance(content, str) or not content.strip():
        return None
    content = content.lstrip("\ufeff")
    target_lower = Path(target_file_name).name.lower()
    for raw_line in content.splitlines():
        line = raw_line.lstrip("\ufeff").strip()
        if not line or line.startswith("#"):
            continue
        match = CHECKSUM_LINE_RE.match(line)
        if not match:
            continue
        digest = match.group(1).lower()
        name = Path(match.group(2).strip()).name.lower()
        if name == target_lower:
            return digest
    return None


def parse_checksum_file(checksum_path: Path, target_file_name: str) -> str | None:
    if not checksum_path.is_file():
        return None
    try:
        return parse_checksum_content(checksum_path.read_text(encoding="utf-8-sig"), target_file_name)
    except Exception:
        return None


def parse_latest_yml(yml_text: str) -> dict | None:
    if not isinstance(yml_text, str) or not yml_text.strip():
        return None
    yml_text = yml_text.lstrip("\ufeff")
    ver_m = re.search(r"^version:\s*['\"]?([^\r\n'\"]+)['\"]?", yml_text, re.MULTILINE)
    path_m = re.search(r"^path:\s*['\"]?([^\r\n'\"]+)['\"]?", yml_text, re.MULTILINE)
    sha512_m = re.search(r"^sha512:\s*['\"]?([A-Za-z0-9+/=]{60,120})['\"]?", yml_text, re.MULTILINE)
    size_matches = re.findall(r"^\s*size:\s*(\d+)", yml_text, re.MULTILINE)
    date_m = re.search(r"^releaseDate:\s*['\"]?([^\r\n'\"]+)['\"]?", yml_text, re.MULTILINE)
    if not ver_m and not sha512_m:
        return None
    return {
        "version": ver_m.group(1).strip() if ver_m else None,
        "fileName": Path(path_m.group(1).strip()).name if path_m else None,
        "sha512": sha512_m.group(1).strip() if sha512_m else None,
        "size": int(size_matches[-1]) if size_matches else None,
        "releaseDate": date_m.group(1).strip() if date_m else None,
    }


def check_authenticode_signature(file_path: Path | str, trusted_publisher: str = "") -> dict:
    if os.name != "nt":
        return {"signed": False, "status": "UnsupportedOS", "statusMessage": "", "subject": "", "trusted": False}
    ps_exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    script = (
        "$s = Get-AuthenticodeSignature -LiteralPath $env:SPB_VERIFY_EXE; "
        "[pscustomobject]@{ Status = [string]$s.Status; StatusMessage = [string]$s.StatusMessage; "
        "Subject = if ($s.SignerCertificate) { [string]$s.SignerCertificate.Subject } else { '' } } "
        "| ConvertTo-Json -Compress"
    )
    env = dict(os.environ, SPB_VERIFY_EXE=str(Path(file_path).resolve()))
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            [str(ps_exe), "-NoProfile", "-NonInteractive", "-Command", script],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=12,
            creationflags=creationflags,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {"signed": False, "status": "Unknown", "statusMessage": "无法读取 Windows 签名信息", "subject": "", "trusted": False}
        parsed = json.loads(proc.stdout.strip())
        valid = parsed.get("Status") == "Valid"
        subject = str(parsed.get("Subject") or "")
        trusted = valid and (not trusted_publisher or trusted_publisher.lower() in subject.lower())
        return {
            "signed": valid,
            "status": str(parsed.get("Status") or "NotSigned"),
            "statusMessage": str(parsed.get("StatusMessage") or ""),
            "subject": subject,
            "trusted": trusted,
        }
    except Exception:
        return {"signed": False, "status": "Unknown", "statusMessage": "无法读取 Windows 签名信息", "subject": "", "trusted": False}


def scan_local_releases(rel_dir: Path, current_version: str = APP_VERSION, platform_name: str | None = None) -> list[dict]:
    entries: list[dict] = []
    pattern = _platform_installer_re(platform_name)
    if rel_dir and rel_dir.is_dir():
        try:
            for item in rel_dir.iterdir():
                if not item.is_dir():
                    continue
                parsed = parse_semver(item.name)
                if not parsed:
                    continue
                installer = next((f for f in item.iterdir() if f.is_file() and pattern.match(f.name)), None)
                if not installer:
                    continue
                cmp_val = compare_semver(parsed["normalized"], current_version)
                entries.append({
                    "version": parsed["normalized"],
                    "tag": item.name,
                    "installerName": installer.name,
                    "installerPath": str(installer),
                    "size": installer.stat().st_size,
                    "hasChecksums": (item / "SHA256SUMS.txt").is_file(),
                    "hasNotes": (item / "RELEASE_NOTES.md").is_file(),
                    "isNewer": cmp_val > 0,
                    "isCurrent": cmp_val == 0,
                    "canRollback": cmp_val < 0,
                })
        except OSError:
            pass
    entries.sort(key=lambda e: (parse_semver(e["version"])["major"], parse_semver(e["version"])["minor"], parse_semver(e["version"])["patch"]), reverse=True)
    return entries


def check_updates(
    *,
    app_dir: Path = APP_DIR,
    current_version: str = APP_VERSION,
    online: bool = True,
    mock_api_url: str = "",
    allow_loopback_mock: bool = False,
    platform_name: str | None = None,
    machine: str | None = None,
) -> dict:
    rel_dir = releases_dir(app_dir)
    local_releases = scan_local_releases(rel_dir, current_version, platform_name=platform_name)
    use_mock = bool(allow_loopback_mock and mock_api_url)
    api_url = mock_api_url if use_mock else GITHUB_RELEASES_API

    online_check_ok = False
    online_error = ""
    remote_latest = None

    if online:
        try:
            raw_bytes = fetch_trusted_bytes(
                api_url,
                current_version=current_version,
                max_bytes=1024 * 1024,
                allow_loopback_mock=use_mock,
                must_match_repo_prefix=not use_mock,
            )
            releases = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(releases, list):
                raise RuntimeError("GitHub Releases 响应结构无效。")

            candidates = []
            for rel in releases:
                if not isinstance(rel, dict) or rel.get("draft") or rel.get("prerelease"):
                    continue
                ver = parse_semver(rel.get("tag_name"))
                if not ver:
                    continue
                assets = rel.get("assets") if isinstance(rel.get("assets"), list) else []
                installer_asset = _pick_installer_asset(assets, platform_name=platform_name, machine=machine)
                if not installer_asset or not isinstance(installer_asset.get("browser_download_url"), str):
                    continue
                assert_trusted_url(
                    installer_asset["browser_download_url"],
                    must_match_repo_prefix=not use_mock,
                    allow_loopback_mock=use_mock,
                )
                sha256_asset, latest_yml_asset = _pick_metadata_assets(
                    assets, installer_asset["name"], platform_name=platform_name
                )
                candidates.append({
                    "version": ver["normalized"],
                    "tag": str(rel.get("tag_name")),
                    "publishedAt": str(rel.get("published_at") or ""),
                    "htmlUrl": str(rel.get("html_url") or f"{GITHUB_REPO_URL}/releases/tag/{rel.get('tag_name')}"),
                    "releaseNotes": str(rel.get("body") or "")[:8000],
                    "installerName": installer_asset["name"],
                    "installerUrl": installer_asset["browser_download_url"],
                    "size": int(installer_asset.get("size") or 0),
                    "sha256Url": str((sha256_asset or {}).get("browser_download_url") or ""),
                    "latestYmlUrl": str((latest_yml_asset or {}).get("browser_download_url") or ""),
                })

            if candidates:
                best = candidates[0]
                for item in candidates[1:]:
                    if compare_semver(item["version"], best["version"]) > 0:
                        best = item
                expected_sha256 = None
                latest_meta = None
                raw_sha256_text = ""
                raw_latest_yml_text = ""
                if best["sha256Url"]:
                    raw_sha256_text = fetch_trusted_bytes(
                        best["sha256Url"],
                        current_version=current_version,
                        max_bytes=64 * 1024,
                        allow_loopback_mock=use_mock,
                        must_match_repo_prefix=not use_mock,
                    ).decode("utf-8-sig", errors="replace")
                    expected_sha256 = parse_checksum_content(raw_sha256_text, best["installerName"])
                if best["latestYmlUrl"]:
                    raw_latest_yml_text = fetch_trusted_bytes(
                        best["latestYmlUrl"],
                        current_version=current_version,
                        max_bytes=64 * 1024,
                        allow_loopback_mock=use_mock,
                        must_match_repo_prefix=not use_mock,
                    ).decode("utf-8-sig", errors="replace")
                    latest_meta = parse_latest_yml(raw_latest_yml_text)

                remote_latest = {
                    "version": best["version"],
                    "tag": best["tag"],
                    "publishedAt": best["publishedAt"],
                    "htmlUrl": best["htmlUrl"],
                    "releaseNotes": best["releaseNotes"],
                    "installerName": best["installerName"],
                    "installerUrl": best["installerUrl"],
                    "size": (latest_meta or {}).get("size") or best["size"],
                    "expectedSha256": expected_sha256,
                    "expectedSha512": (latest_meta or {}).get("sha512"),
                    "hasSha256Sums": bool(expected_sha256),
                    "hasLatestYml": bool((latest_meta or {}).get("sha512")),
                    "rawSha256Text": raw_sha256_text,
                    "rawLatestYmlText": raw_latest_yml_text,
                    "isNewer": compare_semver(best["version"], current_version) > 0,
                }
            online_check_ok = True
        except Exception as exc:
            online_check_ok = False
            online_error = str(exc)

    local_newer = next((r for r in local_releases if r["isNewer"]), None)
    available_update = (
        {"source": "github", **remote_latest}
        if (remote_latest and remote_latest["isNewer"])
        else ({"source": "local", **local_newer} if local_newer else None)
    )

    if not online:
        remote_status = "仅执行了本地发布目录扫描。"
    elif not online_check_ok:
        remote_status = f"在线检查未成功：{online_error}"
    elif not remote_latest:
        remote_status = "已连接 GitHub Releases，仓库暂无正式安装包发布。"
    elif remote_latest["isNewer"]:
        remote_status = f"GitHub Releases 发现新版本 v{remote_latest['version']}"
    else:
        remote_status = f"当前已是最新版本（GitHub 最新 Release：v{remote_latest['version']}）"

    return {
        "currentVersion": current_version,
        "remoteChannelConfigured": True,
        "provider": "github",
        "repo": GITHUB_REPO_SLUG,
        "repoUrl": GITHUB_REPO_URL,
        "remoteStatus": remote_status,
        "onlineCheckOk": online_check_ok,
        "onlineError": online_error,
        "remoteLatest": remote_latest,
        "releasesDir": str(rel_dir),
        "localReleases": local_releases,
        "availableUpdate": available_update,
        "checkedAt": _utc_now(),
    }


def download_and_verify_remote_release(
    *,
    release: dict,
    app_dir: Path = APP_DIR,
    current_version: str = APP_VERSION,
    trusted_publisher: str = "",
    allow_loopback_mock: bool = False,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    if not isinstance(release, dict) or not release.get("installerUrl") or not release.get("installerName") or not release.get("tag"):
        raise ValueError("缺少有效的远程版本元数据。")
    use_mock = bool(allow_loopback_mock)
    assert_trusted_url(
        release["installerUrl"],
        must_match_repo_prefix=not use_mock,
        allow_loopback_mock=use_mock,
    )
    expected_sha256 = release.get("expectedSha256")
    expected_sha512 = release.get("expectedSha512")
    if not expected_sha256 and not expected_sha512:
        raise ValueError("远程 Release 未提供 SHA256SUMS.txt 或 latest.yml 完整性摘要，已拒绝下载。")

    stage_dir = temp_updates_dir(app_dir) / str(release["tag"])
    stage_dir.mkdir(parents=True, exist_ok=True)
    part_file = stage_dir / (str(release["installerName"]) + ".part")
    part_file.unlink(missing_ok=True)

    try:
        download_trusted_file(
            release["installerUrl"],
            part_file,
            current_version=current_version,
            allow_loopback_mock=use_mock,
            must_match_repo_prefix=not use_mock,
            on_progress=on_progress,
        )
        hashes = compute_file_hashes(part_file)
        if expected_sha256 and hashes["sha256"] != str(expected_sha256).lower():
            part_file.unlink(missing_ok=True)
            raise ValueError(
                f"SHA-256 校验不匹配（期望 {str(expected_sha256)[:16]}…，实际 {hashes['sha256'][:16]}…），已删除不可信文件。"
            )
        if expected_sha512 and hashes["sha512"] != str(expected_sha512):
            part_file.unlink(missing_ok=True)
            raise ValueError("latest.yml SHA-512 校验不匹配，已删除不可信文件。")
        if expected_sha512 and release.get("size") and hashes["size"] != int(release["size"]):
            part_file.unlink(missing_ok=True)
            raise ValueError(
                f"安装包字节大小不匹配（期望 {release['size']}，实际 {hashes['size']}），已删除文件。"
            )

        auth = check_authenticode_signature(part_file, trusted_publisher)
        if trusted_publisher and not auth["trusted"]:
            part_file.unlink(missing_ok=True)
            raise ValueError(f"安装包代码签名未通过受信任发布者验证（状态：{auth['status']}）。")

        archive_dir = releases_dir(app_dir) / str(release["tag"])
        archive_dir.mkdir(parents=True, exist_ok=True)
        final_exe = archive_dir / str(release["installerName"])
        shutil.copy2(part_file, final_exe)
        sha_line = f"{hashes['sha256']}  {release['installerName']}\n"
        (archive_dir / "SHA256SUMS.txt").write_text(release.get("rawSha256Text") or sha_line, encoding="utf-8")
        if release.get("rawLatestYmlText"):
            (archive_dir / "latest.yml").write_text(release["rawLatestYmlText"], encoding="utf-8")
        if release.get("releaseNotes"):
            (archive_dir / "RELEASE_NOTES.md").write_text(release["releaseNotes"], encoding="utf-8")
    finally:
        shutil.rmtree(stage_dir, ignore_errors=True)

    return {
        "path": str(final_exe),
        "fileName": str(release["installerName"]),
        "detectedVersion": str(release.get("version") or ""),
        "tag": str(release["tag"]),
        "size": hashes["size"],
        "sha256": hashes["sha256"],
        "expectedSha256": expected_sha256 or hashes["sha256"],
        "checksumFileFound": True,
        "checksumMatched": True,
        "sha512": hashes["sha512"],
        "expectedSha512": expected_sha512,
        "sha512Matched": True if expected_sha512 else None,
        "signed": auth["signed"],
        "authenticodeStatus": auth["status"],
        "signerSubject": auth["subject"],
        "signatureNote": (
            f"Windows 数字签名有效（{auth['subject']}）"
            if auth["signed"]
            else "未附加商业代码签名证书；已通过官方 GitHub Releases HTTPS 来源 + SHA-256"
            + (" / SHA-512 双重" if expected_sha512 else "")
            + "完整性校验。"
        ),
        "source": "github",
    }


def verify_local_installer(file_path: Path | str, trusted_publisher: str = "") -> dict:
    resolved = Path(file_path).resolve()
    if not resolved.is_file():
        raise FileNotFoundError("所选安装包文件不存在。")
    allowed_exts = (".dmg", ".pkg") if sys.platform == "darwin" else (".exe",)
    if resolved.suffix.lower() not in allowed_exts:
        raise ValueError(f"请选择有效的安装包（{' / '.join(allowed_exts)}）。")
    hashes = compute_file_hashes(resolved)
    file_name = resolved.name
    parent = resolved.parent
    expected_sha256 = None
    for sums_name in ("SHA256SUMS.txt", "SHA256SUMS-macos.txt", "SHA256SUMS-macos-arm64.txt", "SHA256SUMS-macos-x64.txt"):
        expected_sha256 = parse_checksum_file(parent / sums_name, file_name)
        if expected_sha256:
            break
    latest_meta = None
    for yml_name in ("latest.yml", "latest-mac.yml", "latest-mac-arm64.yml", "latest-mac-x64.yml"):
        yml_path = parent / yml_name
        if yml_path.is_file():
            latest_meta = parse_latest_yml(yml_path.read_text(encoding="utf-8-sig"))
            if latest_meta:
                break
    expected_sha512 = (
        latest_meta["sha512"]
        if (latest_meta and (not latest_meta.get("fileName") or latest_meta["fileName"].lower() == file_name.lower()))
        else None
    )
    checksum_matched = (expected_sha256 == hashes["sha256"]) if expected_sha256 else None
    sha512_matched = (expected_sha512 == hashes["sha512"]) if expected_sha512 else None
    auth = check_authenticode_signature(resolved, trusted_publisher)
    stem = re.sub(r"-(?:x64|x86|arm64)$", "", resolved.stem, flags=re.IGNORECASE)
    ver_match = re.search(r"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)", stem)
    detected_version = (
        str(latest_meta["version"])
        if (latest_meta and latest_meta.get("version"))
        else (ver_match.group(1) if ver_match else None)
    )
    return {
        "path": str(resolved),
        "fileName": file_name,
        "size": hashes["size"],
        "detectedVersion": detected_version,
        "sha256": hashes["sha256"],
        "expectedSha256": expected_sha256,
        "checksumFileFound": bool(expected_sha256),
        "checksumMatched": checksum_matched,
        "sha512": hashes["sha512"],
        "expectedSha512": expected_sha512,
        "sha512Matched": sha512_matched,
        "signed": auth["signed"],
        "authenticodeStatus": auth["status"],
        "signerSubject": auth["subject"],
        "signatureNote": (
            f"Windows 数字签名有效（{auth['subject']}）"
            if auth["signed"]
            else "本地构建未附加商业代码签名证书；请核对 SHA-256 摘要一致后再执行安装。"
        ),
        "source": "local",
    }


def backup_user_config(app_dir: Path = APP_DIR, reason: str = "pre-update") -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = backups_dir(app_dir) / f"{reason}-{stamp}"
    dest.mkdir(parents=True, exist_ok=True)
    backed_up = []
    for name in ("profiles.json", "known_hosts"):
        src = Path(app_dir) / name
        if src.is_file():
            shutil.copy2(src, dest / name)
            backed_up.append(name)
    manifest = {
        "createdAt": _utc_now(),
        "reason": reason,
        "files": backed_up,
    }
    (dest / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def transaction_file_path(app_dir: Path = APP_DIR) -> Path:
    return Path(app_dir) / "update-transaction.json"


def read_update_transaction(app_dir: Path = APP_DIR) -> dict | None:
    tx_file = transaction_file_path(app_dir)
    if not tx_file.is_file():
        return None
    try:
        data = json.loads(tx_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def write_update_transaction(app_dir: Path = APP_DIR, tx: dict | None = None) -> dict:
    tx_file = transaction_file_path(app_dir)
    tx_file.parent.mkdir(parents=True, exist_ok=True)
    tmp = tx_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(tx or {}, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(tx_file)
    return tx or {}


def evaluate_startup_transaction(app_dir: Path = APP_DIR, current_version: str = APP_VERSION) -> dict | None:
    tx = read_update_transaction(app_dir)
    if not tx or tx.get("status") != "installing":
        return tx
    target = tx.get("toVersion") or ""
    if target and compare_semver(current_version, target) == 0:
        updated = {**tx, "status": "completed", "completedAt": _utc_now()}
        return write_update_transaction(app_dir, updated)
    reason = f"升级安装未完成（当前仍为 v{current_version}，目标 v{target}）。"
    rollback_path = str(tx.get("rollbackInstallerPath") or "")
    updated = {
        **tx,
        "status": "failed",
        "failedAt": _utc_now(),
        "failureReason": reason,
        "rollbackAvailable": bool(rollback_path and Path(rollback_path).is_file()),
    }
    return write_update_transaction(app_dir, updated)


def launch_verified_installer(
    installer_path: Path | str,
    *,
    current_version: str = APP_VERSION,
    target_version: str = "",
    app_dir: Path = APP_DIR,
    rollback_installer_path: str = "",
    launcher: Callable[[Path], None] | None = None,
) -> dict:
    resolved = Path(installer_path).resolve()
    allowed_exts = (".dmg", ".pkg") if sys.platform == "darwin" else (".exe",)
    if not resolved.is_file() or resolved.suffix.lower() not in allowed_exts:
        raise ValueError("安装包文件无效，无法启动安装程序。")
    backup_dir = backup_user_config(app_dir, reason="pre-update")
    tx = write_update_transaction(app_dir, {
        "status": "installing",
        "fromVersion": current_version,
        "toVersion": target_version or current_version,
        "installerPath": str(resolved),
        "backupDir": str(backup_dir),
        "rollbackInstallerPath": rollback_installer_path,
        "startedAt": _utc_now(),
    })
    if launcher is not None:
        launcher(resolved)
    elif os.name == "nt":
        os.startfile(str(resolved))
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(resolved)], start_new_session=True)
    else:
        subprocess.Popen([str(resolved)], start_new_session=True)
    return tx
