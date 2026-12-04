# Changelog

All notable changes to SSH Proxy Bridge are documented in this file.
Versioning follows [Semantic Versioning](https://semver.org/).

## [1.2.0] - 2026-12-04

### Added
- **Auto-Start on Login**: Cross-platform login startup toggle in Settings (`HKCU\...\Run` on Windows, `~/Library/LaunchAgents/com.jqbuilds.sshproxybridge.plist` on macOS) launching quietly to the tray with `--minimized`.
- **Unified Settings Center (`Ctrl+,` / `Cmd+,`)**: Dedicated in-app Settings view with 4 clean tabs — **General & Appearance** (auto-start, live Simplified Chinese / English language switching, Light / Dark / System theme with Windows 11 Light/Dark Acrylic), **Proxy & Editors** (Direct China Mirrors + Split Rules, Fixed Proxy Entry, VS Code / Codex / Antigravity sync), **Mirror Manager**, and **About & Updates**.
- **Live Throughput & Connection Telemetry**: Upgraded top connection status bar with real-time upload/download speed (`↑ KB/s`, `↓ KB/s`), rolling 30-second live speed sparkline micro-chart, active forwarded stream count, cumulative traffic, uptime, and fixed-entry tunnel mode badge.
- **macOS Support & Automated Releases**: Cross-platform macOS paths (`~/Library/Application Support/SSHProxyBridge`), native macOS font fallback (`SF Pro Text` / `PingFang SC`), `.dmg` auto-updater asset matching (Apple Silicon `arm64` & Intel `x64`), PyInstaller `bridge_macos.spec`, `scripts/build-macos.sh`, GitHub Actions macOS DMG release workflow (`.github/workflows/build-macos.yml`), and complete [macOS Installation Guide](docs/INSTALL_MACOS.md).

### Changed
- **Refined Main Dashboard Layout**: Moved advanced proxy toggle checkboxes and Mirror Manager into the Settings Center while displaying compact active-policy pills on the Proxy card, eliminating vertical overflow and title clipping at `1040×660`.

## [1.1.0] - 2026-12-03

### Added
- **Fixed Proxy Entry (Stable Local Loopback Relay)**: Deploys a zero-dependency per-user loopback TCP relay (`~/.config/ssh-proxy-bridge/relay.py`) listening on a permanent fixed port (`127.0.0.1:<remote_port>`, e.g. `17890`) while the underlying SSH reverse tunnel dynamically binds an ephemeral port (`127.0.0.1:0`) tracked in `~/.config/ssh-proxy-bridge/tunnel` under the 45-second lease. Long-running processes such as Antigravity `language_server` (`--persistent_mode`), VS Code / Codex extensions, and background agents no longer fail with `connection refused` or OAuth `HTTP 502` after SSH reconnects or port rotations, with automatic fallback to direct tunnel mode if `python3` is absent or the fixed port is owned by another application.
- **Antigravity Remote Server Proxy Sync**: When "同时配置 VS Code / Codex" is enabled and `~/.antigravity-server` exists on the server, automatically syncs and safely restores `~/.antigravity-server/data/Machine/settings.json` alongside VS Code Remote SSH.

### Fixed
- **Prevent `settings.json` Blank-Line Bloat**: Fixed `vscode_proxy.patch_settings` so removing managed proxy keys removes the entire empty line cleanly instead of accumulating blank lines across repeated enable/disable cycles.
- **Fixed `remote_port` Drift**: With Stable Relay enabled, the saved server proxy port in `profiles.json` stays fixed across reconnects instead of drifting to random ephemeral ports.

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
