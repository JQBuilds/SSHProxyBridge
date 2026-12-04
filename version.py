"""Application version, repository identity, and build metadata."""
from __future__ import annotations

import json
import sys
from pathlib import Path

APP_NAME = "SSH Proxy Bridge"
APP_VERSION = "1.2.0"
GITHUB_OWNER = "JQBuilds"
GITHUB_REPO = "SSHProxyBridge"
GITHUB_REPO_SLUG = f"{GITHUB_OWNER}/{GITHUB_REPO}"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO_SLUG}"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO_SLUG}/releases"
DEFAULT_INSTALL_DIR = r"D:\Program Files\SSH Proxy Bridge"


def _asset_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).parent))


def load_build_info(asset_dir: Path | None = None) -> dict:
    """Load optional build-info.json stamped at release time."""
    base = asset_dir or _asset_dir()
    info = {
        "name": APP_NAME,
        "version": APP_VERSION,
        "buildDate": "",
        "gitCommit": "",
        "signed": False,
        "channel": "github",
        "repo": GITHUB_REPO_SLUG,
        "repoUrl": GITHUB_REPO_URL,
    }
    meta_file = base / "build-info.json"
    if meta_file.is_file():
        try:
            loaded = json.loads(meta_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                for key in ("version", "buildDate", "gitCommit", "signed", "channel"):
                    if key in loaded and loaded[key] is not None:
                        info[key] = loaded[key]
        except Exception:
            pass
    return info
