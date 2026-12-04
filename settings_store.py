"""Cross-platform application settings persistence (language, theme, auto-start)."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from bridge import APP_DIR

VALID_LANGUAGES = ("zh_CN", "en_US")
VALID_THEMES = ("light", "dark", "system")


@dataclass
class AppSettings:
    language: str = "zh_CN"
    theme: str = "light"
    auto_start: bool = False

    def validate(self) -> "AppSettings":
        if self.language not in VALID_LANGUAGES:
            self.language = "zh_CN"
        if self.theme not in VALID_THEMES:
            self.theme = "light"
        self.auto_start = bool(self.auto_start)
        return self


class SettingsStore:
    def __init__(self, directory: Path = APP_DIR):
        self.directory = Path(directory)
        self.path = self.directory / "settings.json"

    def load(self) -> AppSettings:
        if not self.path.is_file():
            return AppSettings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return AppSettings()
            allowed = {f.name for f in fields(AppSettings)}
            return AppSettings(**{k: v for k, v in raw.items() if k in allowed}).validate()
        except Exception:
            return AppSettings()

    def save(self, settings: AppSettings) -> AppSettings:
        clean = settings.validate()
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(clean), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)
        return clean
