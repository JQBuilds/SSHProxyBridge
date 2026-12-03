# Changelog

All notable changes to SSH Proxy Bridge are documented in this file.
Versioning follows [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-03

### Added
- **Windows x64 NSIS Installer**: Self-contained PySide6 + Paramiko desktop installer (`SSHProxyBridge-Setup-1.0.0-x64.exe`), defaulting to `D:\Program Files\SSH Proxy Bridge` (falling back to `C:\Program Files\SSH Proxy Bridge` when `D:\` is absent), with Start Menu & Desktop shortcuts, Windows Add/Remove Programs registration, upgrade-in-place, and clean uninstaller that preserves `%APPDATA%\SSHProxyBridge`.
- **Verified GitHub Releases Update & Rollback Architecture (`JQBuilds/SSHProxyBridge`)**:
  1. Strict HTTPS host & repository allowlist (`api.github.com` / `github.com/JQBuilds/SSHProxyBridge` / GitHub release asset CDNs).
  2. Dual cryptographic integrity verification (`SHA256SUMS.txt` SHA-256 + `latest.yml` SHA-512 & exact byte size) plus Windows Authenticode inspection.
  3. Three-step user-authorized workflow (Check -> Download & Verify -> Auto-Backup & Launch Installer; zero silent background installs).
  4. Automatic pre-update backup of `profiles.json` and `known_hosts`, startup update transaction guard (`update-transaction.json`), and local release archive for offline upgrade or rollback.
- **Release & Publish Automation**: `scripts/build-release.ps1` (PyInstaller onedir + NSIS x64 + `latest.yml` + `SHA256SUMS.txt`) and `scripts/publish-github-release.ps1` (pre-upload secret/path scanner + Git tag + GitHub Release uploader).
- **Open-Source Release**: MIT License, sanitized test suite, and complete installation/update documentation.

### Included Core Features
- SSH reverse TCP proxy tunnel with automatic idle port fallback, 45-second lease auto-expiry, heartbeat monitoring, and automatic reconnect.
- China domestic mirror split-routing (`NO_PROXY` / `http.noProxy`) covering ModelScope, HF Mirror, TUNA, USTC, Aliyun, Tencent, Huawei Cloud, and custom rules.
- Remote Python / Conda / ModelScope / Hugging Face / APT / Docker mirror inspector, connectivity probe, and backup-backed switcher.
- Remote VS Code / Codex proxy configuration sync with safe backup and restore.
- Frameless Windows 11 Acrylic glass UI, single-instance activation, and background Windows system tray mode.
