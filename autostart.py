"""Cross-platform login auto-start management (Windows Registry / macOS LaunchAgent)."""
from __future__ import annotations

import plistlib
import sys
from pathlib import Path

WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_VALUE_NAME = "SSHProxyBridge"
MAC_LABEL = "com.jqbuilds.sshproxybridge"


def launch_command_args(executable: str | None = None, app_script: Path | None = None) -> list[str]:
    """Return command-line arguments used to launch the app minimized at login."""
    if getattr(sys, "frozen", False):
        exe = executable or sys.executable
        return [str(Path(exe).resolve()), "--minimized"]
    py_exe = Path(executable or sys.executable).resolve()
    if sys.platform == "win32" and py_exe.name.lower() == "python.exe":
        pythonw = py_exe.with_name("pythonw.exe")
        if pythonw.is_file():
            py_exe = pythonw
    script = (app_script or (Path(__file__).resolve().parent / "app.py")).resolve()
    return [str(py_exe), str(script), "--minimized"]


def _format_win_command(args: list[str]) -> str:
    return " ".join(f'"{a}"' if (" " in a or not a.startswith("-")) else a for a in args)


def _mac_plist_path(launch_agents_dir: Path | None = None) -> Path:
    base = launch_agents_dir or (Path.home() / "Library" / "LaunchAgents")
    return base / f"{MAC_LABEL}.plist"


def is_autostart_supported(platform_name: str | None = None) -> bool:
    plat = platform_name or sys.platform
    return plat in ("win32", "darwin")


def get_autostart_enabled(
    *,
    platform_name: str | None = None,
    launch_agents_dir: Path | None = None,
) -> bool:
    plat = platform_name or sys.platform
    if plat == "win32":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, WIN_VALUE_NAME)
                return bool(str(value).strip())
        except OSError:
            return False
    if plat == "darwin":
        plist_path = _mac_plist_path(launch_agents_dir)
        if not plist_path.is_file():
            return False
        try:
            data = plistlib.loads(plist_path.read_bytes())
            return bool(data.get("RunAtLoad"))
        except Exception:
            return False
    return False


def set_autostart_enabled(
    enabled: bool,
    *,
    platform_name: str | None = None,
    executable: str | None = None,
    app_script: Path | None = None,
    launch_agents_dir: Path | None = None,
) -> bool:
    plat = platform_name or sys.platform
    args = launch_command_args(executable=executable, app_script=app_script)

    if plat == "win32":
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, WIN_VALUE_NAME, 0, winreg.REG_SZ, _format_win_command(args))
            else:
                try:
                    winreg.DeleteValue(key, WIN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return enabled

    if plat == "darwin":
        plist_path = _mac_plist_path(launch_agents_dir)
        if enabled:
            plist_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "Label": MAC_LABEL,
                "ProgramArguments": args,
                "RunAtLoad": True,
                "KeepAlive": False,
                "ProcessType": "Interactive",
            }
            tmp = plist_path.with_suffix(".tmp")
            tmp.write_bytes(plistlib.dumps(payload))
            tmp.replace(plist_path)
        else:
            plist_path.unlink(missing_ok=True)
        return enabled

    raise RuntimeError("当前操作系统暂不支持自动配置开机自启。")
