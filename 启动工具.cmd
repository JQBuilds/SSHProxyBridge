@echo off
cd /d "%~dp0"
if exist "D:\Program Files\SSH Proxy Bridge\SSH Proxy Bridge.exe" (
    start "" "D:\Program Files\SSH Proxy Bridge\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\stability\SSH Proxy Bridge.exe" (
    start "" "dist\stability\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\auto-port\SSH Proxy Bridge.exe" (
    start "" "dist\auto-port\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\forwarding-fix\SSH Proxy Bridge.exe" (
    start "" "dist\forwarding-fix\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\reverse-link\SSH Proxy Bridge.exe" (
    start "" "dist\reverse-link\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\background\SSH Proxy Bridge.exe" (
    start "" "dist\background\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\mirror-manager-v2\SSH Proxy Bridge.exe" (
    start "" "dist\mirror-manager-v2\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\mirror-manager\SSH Proxy Bridge.exe" (
    start "" "dist\mirror-manager\SSH Proxy Bridge.exe"
    exit /b
)
if exist "dist\SSH Proxy Bridge.exe" (
    start "" "dist\SSH Proxy Bridge.exe"
    exit /b
)
if exist ".venv-desktop\Scripts\pythonw.exe" (
    start "" ".venv-desktop\Scripts\pythonw.exe" "app.py"
    exit /b
)
echo Please run the packaged EXE in dist, or install Python and requirements.txt.
pause
