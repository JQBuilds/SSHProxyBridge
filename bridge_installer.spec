# -*- mode: python ; coding: utf-8 -*-
# Onedir PyInstaller spec for the Windows NSIS installer (fast instant startup).
from importlib.util import find_spec
from pathlib import Path

qt_dir = Path(next(iter(find_spec('PySide6').submodule_search_locations)))
runtime_names = (
    'VCRUNTIME140.dll',
    'VCRUNTIME140_1.dll',
    'MSVCP140.dll',
    'MSVCP140_1.dll',
    'MSVCP140_2.dll',
)
runtime = [(str(qt_dir / name), '.') for name in runtime_names if (qt_dir / name).is_file()]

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

a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=runtime,
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'PySide6.QtQml', 'PySide6.QtQuick'],
    noarchive=False,
    optimize=0,
)


def system_dll(name):
    filename = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
    return filename.startswith('api-ms-win-') or filename.startswith('ext-ms-win-') or filename == 'ucrtbase.dll'


a.binaries = [entry for entry in a.binaries if not system_dll(entry[0])]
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
    icon=['assets/bridge.ico'],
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
