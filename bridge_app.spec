# -*- mode: python ; coding: utf-8 -*-
# Keep the UI runtime self-contained without copying Windows system DLLs from
# unrelated programs on this machine's PATH.
from importlib.util import find_spec
from pathlib import Path

qt_dir = Path(next(iter(find_spec('PySide6').submodule_search_locations)))
runtime_names = ('VCRUNTIME140.dll', 'VCRUNTIME140_1.dll', 'MSVCP140.dll',
                 'MSVCP140_1.dll', 'MSVCP140_2.dll')
runtime = [(str(qt_dir / name), '.') for name in runtime_names if (qt_dir / name).is_file()]
a = Analysis(
    ['app.py'], pathex=[], binaries=runtime,
    datas=[('assets/bridge.ico', 'assets'), ('assets/bridge-mark.png', 'assets'), ('remote_hook.sh', '.'), ('remote_control.sh', '.'), ('remote_relay.py', '.'), ('mirrors_worker.py', '.')],
    hiddenimports=[], hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=['tkinter', 'PySide6.QtQml', 'PySide6.QtQuick'], noarchive=False, optimize=0,
)
def system_dll(name):
    filename = name.replace('\\', '/').rsplit('/', 1)[-1].lower()
    return filename.startswith('api-ms-win-') or filename.startswith('ext-ms-win-') or filename == 'ucrtbase.dll'
a.binaries = [entry for entry in a.binaries if not system_dll(entry[0])]
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name='SSH Proxy Bridge',
    debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
    runtime_tmpdir=None, console=False, disable_windowed_traceback=False,
    icon=['assets/bridge.ico'],
)
