param(
  [switch]$SkipInstallDeps,
  [switch]$SkipPyInstaller,
  [string]$NsisPath = ''
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

$taskPython = Join-Path $root '.venv-desktop\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
  py -3.12 -m venv (Join-Path $root '.venv-desktop')
  if ($LASTEXITCODE -ne 0) { throw 'Cannot create virtual environment.' }
}

if (-not $SkipInstallDeps) {
  & $taskPython -m pip install --quiet -r (Join-Path $root 'requirements.txt') 'pyinstaller>=6,<7'
  if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}

$version = (& $taskPython -c "import version; print(version.APP_VERSION)").Trim()
if (-not $version) { throw 'Cannot read APP_VERSION from version.py' }
$repoSlug = (& $taskPython -c "import version; print(version.GITHUB_REPO_SLUG)").Trim()
$commit = (git -C $root rev-parse --short HEAD 2>$null)
if (-not $commit) { $commit = 'local' }
$buildDate = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')

Write-Host "=== SSH Proxy Bridge Release Build v$version ($commit) ==="

# 1. Stamp build-info.json
$buildInfo = [ordered]@{
  version   = $version
  buildDate = $buildDate
  gitCommit = $commit
  signed    = $false
  channel   = 'github'
  repo      = $repoSlug
}
$buildInfo | ConvertTo-Json -Depth 4 | Set-Content -Path (Join-Path $root 'build-info.json') -Encoding UTF8

# 2. Build self-contained PyInstaller onedir app bundle
$stageDist = Join-Path $root 'build\installer-stage'
$stageWork = Join-Path $root 'build\installer-work'
$stageAppDir = Join-Path $stageDist 'SSH Proxy Bridge'
$builtExe = Join-Path $stageAppDir 'SSH Proxy Bridge.exe'

if (-not $SkipPyInstaller) {
  Write-Host '--- Building PyInstaller onedir bundle ---'
  if (Test-Path -LiteralPath $stageDist) { Remove-Item -Recurse -Force -LiteralPath $stageDist }

  $origPath = $env:PATH
  try {
    $basePy = (& $taskPython -c 'import sys; print(sys.base_prefix)').Trim()
    $env:PATH = "$root\.venv-desktop\Scripts;$basePy;$env:SystemRoot\System32;$env:SystemRoot"
    & $taskPython -m PyInstaller --noconfirm --clean --distpath $stageDist --workpath $stageWork (Join-Path $root 'bridge_installer.spec')
    if ($LASTEXITCODE -ne 0) { throw 'PyInstaller packaging failed.' }
  } finally {
    $env:PATH = $origPath
  }
} else {
  $internalMeta = Join-Path $stageAppDir '_internal\build-info.json'
  if (Test-Path -LiteralPath (Split-Path -Parent $internalMeta)) {
    Copy-Item -LiteralPath (Join-Path $root 'build-info.json') -Destination $internalMeta -Force
  }
}

if (-not (Test-Path -LiteralPath $builtExe)) { throw "Packaged executable missing: $builtExe" }

# 3. Locate NSIS (makensis.exe)
function Find-MakeNsis([string]$Explicit) {
  if ($Explicit -and (Test-Path -LiteralPath $Explicit)) { return $Explicit }
  $cmd = Get-Command makensis.exe -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  $candidates = @(
    'C:\Program Files (x86)\NSIS\makensis.exe',
    'C:\Program Files\NSIS\makensis.exe',
    'D:\Program Files\NSIS\makensis.exe'
  )
  foreach ($c in $candidates) {
    if (Test-Path -LiteralPath $c) { return $c }
  }
  $searchRoots = @(
    'D:\AgentNexus\data\electron-builder-cache',
    (Join-Path $env:LOCALAPPDATA 'electron-builder\Cache')
  )
  foreach ($sr in $searchRoots) {
    if (Test-Path -LiteralPath $sr) {
      $found = Get-ChildItem -Path $sr -Recurse -Filter 'makensis.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($found) { return $found.FullName }
    }
  }
  return $null
}

$makensis = Find-MakeNsis $NsisPath
if (-not $makensis) {
  throw 'NSIS makensis.exe not found. Install NSIS or pass -NsisPath <path-to-makensis.exe>.'
}
Write-Host "Using NSIS: $makensis"

# 4. Compile NSIS x64 Installer
Write-Host '--- Compiling Windows x64 NSIS Installer ---'
$releaseDist = Join-Path $root 'release-dist'
New-Item -ItemType Directory -Path $releaseDist -Force | Out-Null
$installerName = "SSHProxyBridge-Setup-$version-x64.exe"
$builtInstaller = Join-Path $releaseDist $installerName
if (Test-Path -LiteralPath $builtInstaller) { Remove-Item -Force -LiteralPath $builtInstaller }

& $makensis `
  "/DAPP_VERSION=$version" `
  "/DSTAGE_DIR=$stageAppDir" `
  "/DROOT_DIR=$root" `
  "/DOUT_FILE=$builtInstaller" `
  (Join-Path $root 'installer\installer.nsi')
if ($LASTEXITCODE -ne 0) { throw 'NSIS compilation failed.' }
if (-not (Test-Path -LiteralPath $builtInstaller)) { throw "Installer not created: $builtInstaller" }

# 5. Assemble release folder releases\v<version>\
$releaseDir = Join-Path $root "releases\v$version"
New-Item -ItemType Directory -Path $releaseDir -Force | Out-Null
$destInstaller = Join-Path $releaseDir $installerName
Copy-Item -LiteralPath $builtInstaller -Destination $destInstaller -Force

$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $destInstaller).Hash.ToLower()
$sha512Alg = [System.Security.Cryptography.SHA512]::Create()
$fs = [System.IO.File]::OpenRead($destInstaller)
try {
  $sizeBytes = $fs.Length
  $sha512 = [Convert]::ToBase64String($sha512Alg.ComputeHash($fs))
} finally {
  $fs.Dispose()
  $sha512Alg.Dispose()
}

$utf8NoBom = New-Object System.Text.UTF8Encoding($false)
$destLatestYml = Join-Path $releaseDir 'latest.yml'
$latestYmlContent = @"
version: $version
files:
  - url: $installerName
    sha512: $sha512
    size: $sizeBytes
path: $installerName
sha512: $sha512
releaseDate: '$buildDate'
"@
[System.IO.File]::WriteAllText($destLatestYml, $latestYmlContent, $utf8NoBom)

$ymlSha256 = (Get-FileHash -Algorithm SHA256 -LiteralPath $destLatestYml).Hash.ToLower()
$sumsContent = "$hash  $installerName`n$ymlSha256  latest.yml`n"
[System.IO.File]::WriteAllText((Join-Path $releaseDir 'SHA256SUMS.txt'), $sumsContent, $utf8NoBom)

@"
# SSH Proxy Bridge v$version Release Notes

- **Version**: v$version
- **Git Commit**: $commit
- **Build Date (UTC)**: $buildDate
- **Platform**: Windows x64 (NSIS Installer)
- **Official Update Channel**: https://github.com/$repoSlug/releases
- **Installer**: ``$installerName`` ($sizeBytes bytes)
- **SHA-256**: ``$hash``
- **SHA-512 (Base64)**: ``$sha512``
- **Signature**: Unsigned (local build; verified via HTTPS GitHub Releases + ``SHA256SUMS.txt`` & ``latest.yml``)

## Highlights
- **Fixed Proxy Entry (Stable Local Relay)**: Keeps a permanent loopback port (e.g. ``127.0.0.1:17890``) via ``~/.config/ssh-proxy-bridge/relay.py`` while the SSH reverse tunnel rotates ephemeral ports cleanly underneath — eliminating ``connection refused`` / OAuth ``HTTP 502`` errors for persistent remote processes like Antigravity ``language_server`` and VS Code / Codex without restarting them.
- **Antigravity Remote Sync & Clean JSONC Restore**: Syncs ``~/.antigravity-server/data/Machine/settings.json`` when present alongside VS Code Remote SSH, and fixes blank-line accumulation when restoring ``settings.json``.
- **Windows x64 NSIS Installer**: Self-contained PySide6 + Paramiko desktop application defaulting to ``D:\Program Files\SSH Proxy Bridge`` (automatic fallback to ``C:\Program Files\SSH Proxy Bridge`` when ``D:\`` is absent), with Start Menu & Desktop shortcuts, upgrade-in-place, and clean uninstaller that preserves user profiles in ``%APPDATA%\SSHProxyBridge``.
- **Verified GitHub Releases Auto-Updater & Rollback**:
  1. Strict HTTPS host & repository allowlist (``$repoSlug``).
  2. Dual cryptographic integrity verification (``SHA256SUMS.txt`` SHA-256 + ``latest.yml`` SHA-512 & exact byte size) plus Windows Authenticode inspection.
  3. Three-step user-authorized upgrade (Check -> Download & Verify -> Auto-Backup Config & Launch Installer; zero silent background installs).
  4. Automatic pre-update backup of ``profiles.json`` and ``known_hosts``, startup transaction verification, and local version archive for offline rollback.
- **Core Capabilities**: SSH reverse proxy bridge, smart China mirror split-routing (``NO_PROXY``), remote Python/Conda/ModelScope mirror manager, VS Code / Codex remote proxy sync, auto-reconnect, automatic free port allocation, and Windows system tray background mode.
"@ | Set-Content -Path (Join-Path $releaseDir 'RELEASE_NOTES.md') -Encoding UTF8

@"
# SSH Proxy Bridge v$version 安装、升级与卸载说明

## 系统要求
- Windows 10 / 11 (x64)
- 无需在 Windows 安装 Python（已自包含打包 PySide6 与 Paramiko 运行库）。

## 安装步骤
1. 校验安装包完整性：
   ````powershell
   Get-FileHash -Algorithm SHA256 ".\$installerName"
   ````
   核对结果与 ``SHA256SUMS.txt`` 一致。
2. 双击运行 ``$installerName``：
   - 默认安装目录：``D:\Program Files\SSH Proxy Bridge``（若本机无 D 盘则自动回退到 ``C:\Program Files\SSH Proxy Bridge``，也可在向导中自定义）。
   - 向导自动创建桌面快捷方式与开始菜单快捷方式，并在 Windows「设置 → 应用」注册卸载项。
3. 安装完成后，可通过桌面快捷方式、开始菜单或 ``D:\Program Files\SSH Proxy Bridge\SSH Proxy Bridge.exe`` 启动。

## 数据隔离与升级
- 程序安装目录：``D:\Program Files\SSH Proxy Bridge``
- 用户配置、主机指纹、升级前备份与本地版本归档：``%APPDATA%\SSHProxyBridge``
- 在软件右上角点击 **v$version · 更新**（或托盘菜单 → **检查更新**）即可从 GitHub Releases 检查、下载、双重校验并覆盖升级；也可直接运行新版安装包覆盖安装，用户配置与主机指纹默认完整保留。

## 卸载
- 通过 Windows「设置 → 应用」或安装目录中的 ``Uninstall SSH Proxy Bridge.exe`` 卸载。
- 卸载仅移除应用程序文件、快捷方式及注册表项，**默认保留** ``%APPDATA%\SSHProxyBridge`` 中的服务器配置与已知主机指纹。
"@ | Set-Content -Path (Join-Path $releaseDir 'INSTALL.md') -Encoding UTF8

@"
# SSH Proxy Bridge v$version Known Issues

1. **Unsigned Installer**: No commercial Windows code-signing certificate is configured for this open-source build. Windows SmartScreen may display an unknown publisher prompt; always verify ``SHA256SUMS.txt`` and ``latest.yml`` before launching.
2. **User-Authorized Upgrade Flow**: Remote updates via GitHub Releases (``$repoSlug``) require explicit user confirmation after dual SHA-256 / SHA-512 verification and automatic config backup; silent background installation is intentionally disabled.
3. **Existing Running Instance**: Before upgrading from older portable builds, exit the old tray icon first so the new installed instance takes over cleanly.
"@ | Set-Content -Path (Join-Path $releaseDir 'KNOWN_ISSUES.md') -Encoding UTF8

Write-Host "=== RELEASE READY: $releaseDir ==="
Write-Host "Installer: $destInstaller ($sizeBytes bytes)"
Write-Host "SHA256:    $hash"
