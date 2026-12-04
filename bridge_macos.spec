# -*- mode: python ; coding: utf-8 -*-
# PyInstaller macOS .app bundle spec for SSH Proxy Bridge.
from pathlib import Path
import version

datas = [
    ('assets/bridge.ico', 'assets'),
    ('assets/bridge-mark.png', 'assets'),
    ('remote_hook.sh', '.'),
    ('remote_control.sh', '.'),
    ('remote_relay.py', '.'),
    ('mirrors_worker.py', '.'),
]
for optional_file in ('build-info.json', 'LICENSE', 'CHANGELOG.md'):
    if Path(optional_file).is_file():
        datas.append((optional_file, '.'))

icon_path = 'build/macos/bridge.icns' if Path('build/macos/bridge.icns').is_file() else None

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'PySide6.QtQml', 'PySide6.QtQuick'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SSH Proxy Bridge',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=icon_path,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='SSH Proxy Bridge',
)
app = BUNDLE(
    coll,
    name='SSH Proxy Bridge.app',
    icon=icon_path,
    bundle_identifier='com.jqbuilds.sshproxybridge',
    info_plist={
        'CFBundleName': 'SSH Proxy Bridge',
        'CFBundleDisplayName': 'SSH Proxy Bridge',
        'CFBundleShortVersionString': version.APP_VERSION,
        'CFBundleVersion': version.APP_VERSION,
        'LSMinimumSystemVersion': '12.0',
        'NSHighResolutionCapable': True,
        'LSUIElement': False,
    },
)
