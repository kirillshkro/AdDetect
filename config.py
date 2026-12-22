"""Настройки программы AdDetect: чтение/запись конфигурации в INI-файл.

Файл конфигурации размещается в стандартном для операционной системы каталоге:
- Linux (XDG Base Directory Specification): $XDG_CONFIG_HOME/AdDetect, а при её
  отсутствии — ~/.config/AdDetect.
- Windows: %APPDATA%/AdDetect.

Используется только стандартной библиотекой.
"""
import configparser
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

from http_client import ProxyConfig

# Имя приложения, используемое для каталога конфигурации.
APP_NAME = "AdDetect"
# Имя файла конфигурации.
CONFIG_FILE_NAME = "ad_detect.ini"


# ---------------------------------------------------------------------------
# Расположение файла конфигурации (стандарты Linux и Windows)
# ---------------------------------------------------------------------------
def get_config_dir() -> Path:
    """Возвращает стандартный каталог конфигурации приложения.

    Linux (XDG Base Directory Specification): $XDG_CONFIG_HOME/AdDetect, а если
    XDG_CONFIG_HOME не задан — ~/.config/AdDetect.
    Windows: %APPDATA%/AdDetect.
    """
    if sys.platform == "win32":
        app_data = os.environ.get("APPDATA")
        base = Path(app_data) if app_data else Path.home() / "AppData" / "Roaming"
    else:
        xdg_config_home = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg_config_home) if xdg_config_home else Path.home() / ".config"
    return base / APP_NAME


def get_config_file() -> Path:
    """Полный путь к файлу конфигурации (INI)."""
    return get_config_dir() / CONFIG_FILE_NAME


# ---------------------------------------------------------------------------
# Модель настроек программы
# ---------------------------------------------------------------------------
@dataclass
class ProgramConfig:
    """Настройки программы AdDetect (сохраняются в INI-файле)."""

    http: str = ""
    https: str = ""
    socks5: str = ""
    pages: int | None = 1
    max_videos: int | None = None
    categories: list[str] = field(default_factory=lambda: ["sponsor"])
    sleep: float = 0.2

    def to_proxy_config(self) -> ProxyConfig:
        """Возвращает ProxyConfig из настроек прокси."""
        return ProxyConfig(
            http=self.http or None,
            https=self.https or None,
            socks5=self.socks5 or None,
        )


# ---------------------------------------------------------------------------
# Чтение и запись конфигурации
# ---------------------------------------------------------------------------
def load_config() -> ProgramConfig:
    """Читает настройки из файла конфигурации (при отсутствии — по умолчанию)."""
    parser = configparser.ConfigParser()
    try:
        parser.read(get_config_file(), encoding="utf-8")
    except (OSError, configparser.Error):
        return ProgramConfig()

    def _get(section: str, key: str, default: str = "") -> str:
        if parser.has_section(section) and parser.has_option(section, key):
            return parser.get(section, key)
        return default

    pages_str = _get("detection", "pages", "1").strip()
    try:
        pages = int(pages_str) if pages_str else None
    except ValueError:
        pages = 1
    max_videos_str = _get("detection", "max_videos", "").strip()
    try:
        max_videos = int(max_videos_str) if max_videos_str else None
    except ValueError:
        max_videos = None
    categories = [
        c.strip() for c in _get("detection", "categories", "sponsor").split(",") if c.strip()
    ]
    try:
        sleep = float(_get("detection", "sleep", "0.2"))
    except ValueError:
        sleep = 0.2

    return ProgramConfig(
        http=_get("proxy", "http"),
        https=_get("proxy", "https"),
        socks5=_get("proxy", "socks5"),
        pages=pages,
        max_videos=max_videos,
        categories=categories,
        sleep=sleep,
    )


def save_config(config: ProgramConfig) -> None:
    """Записывает настройки в файл конфигурации (создаёт каталог при необходимости)."""
    parser = configparser.ConfigParser()
    parser.add_section("proxy")
    parser.set("proxy", "http", config.http)
    parser.set("proxy", "https", config.https)
    parser.set("proxy", "socks5", config.socks5)

    parser.add_section("detection")
    parser.set(
        "detection", "pages", str(config.pages) if config.pages is not None else ""
    )
    parser.set(
        "detection",
        "max_videos",
        str(config.max_videos) if config.max_videos is not None else "",
    )
    parser.set("detection", "categories", ",".join(config.categories))
    parser.set("detection", "sleep", str(config.sleep))

    path = get_config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        parser.write(f)
