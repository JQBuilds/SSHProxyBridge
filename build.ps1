$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$taskPython = Join-Path $PSScriptRoot '.venv-desktop\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $taskPython)) {
    py -3.12 -m venv .venv-desktop
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create virtual environment.' }
}
& $taskPython -m pip install -r requirements.txt 'pyinstaller>=6,<7'
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
$taskOriginalPath = $env:PATH
try {
    $taskBasePython = & $taskPython -c 'import sys; print(sys.base_prefix)'
    $env:PATH = "$PSScriptRoot\.venv-desktop\Scripts;$taskBasePython;$env:SystemRoot\System32;$env:SystemRoot"
    & $taskPython -m PyInstaller --noconfirm --clean --distpath dist/stability --workpath build/stability bridge_app.spec
    if ($LASTEXITCODE -ne 0) { throw 'Packaging failed.' }
} finally {
    $env:PATH = $taskOriginalPath
}
Copy-Item -LiteralPath README.md -Destination 'dist\stability\使用说明.md'
# Preserve the launch path used by existing pinned taskbar shortcuts.
if (Test-Path -LiteralPath 'dist\auto-port') {
    Copy-Item -LiteralPath 'dist\stability\SSH Proxy Bridge.exe' -Destination 'dist\auto-port\SSH Proxy Bridge.exe' -Force
    Copy-Item -LiteralPath README.md -Destination 'dist\auto-port\使用说明.md' -Force
}
Compress-Archive -LiteralPath 'dist\stability\SSH Proxy Bridge.exe', 'dist\stability\使用说明.md' -DestinationPath 'dist\SSHProxyBridge-Windows.zip' -Force
