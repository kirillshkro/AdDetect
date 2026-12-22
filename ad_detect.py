#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ad_detect.py — ядро AdDetect: константы, переводы, вспомогательные функции
форматирования и точка входа CLI.

HTTP-клиент с поддержкой прокси вынесен в http_client.py. Используется GUI
(gui/app.py) и модулем логики обнаружения (gui/logic.py).
Работает только стандартной библиотекой Python.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from config import load_config, ProgramConfig
from http_client import HttpClient, ProxyConfig, _proxy_url_is_set

__all__ = [
    "BROWSE_URL",
    "SPONSORBLOCK_HOST",
    "YOUTUBE_HOST",
    "VIDEOS_TAB_PARAMS",
    "DEFAULT_PROXY",
    "HttpClient",
    "ProxyConfig",
    "fmt_time",
    "sanitize_filename",
    "_",
    "main",
]

__version__ = "1.0.0"
__author__ = "Kirill Shkrogalev"

# ---------------------------------------------------------------------------
# Кодировка консоли
# ---------------------------------------------------------------------------
# Help-текст и сообщения содержат кириллицу. Чтобы frozen-бинарник (PyInstaller)
# не падал с UnicodeEncodeError на консолях с не-UTF-8 кодировкой (например,
# cp1252), принудительно выводим UTF-8; на Windows дополнительно переключаем
# код-страницу консоли в UTF-8 (65001), чтобы кириллица отображалась корректно.
if sys.platform == "win32":
    import ctypes

    try:
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
    except Exception:
        pass

for _stream in (sys.stdout, sys.stderr):
    reconfigure = getattr(_stream, "reconfigure", None)
    if reconfigure is not None:
        try:
            reconfigure(encoding="utf-8")
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Переводы
# ---------------------------------------------------------------------------
# Пользовательский текст (help, сообщения, ошибки) локализуется через файлы
# translations/<lang>.json. Язык определяется по локали окружения; по умолчанию
# — русский. Если перевод не найден, используется исходный (русский) текст.
_SUPPORTED_LANGS = ("ru", "en")
_DEFAULT_LANG = "ru"


def _detect_language() -> str:
    """Определяет язык по переменным окружения / локали системы."""
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(var)
        if not value:
            continue
        code = value.split("_")[0].split(".")[0].split("@")[0].lower()
        if code in _SUPPORTED_LANGS:
            return code
    try:
        import locale
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            lang = locale.getdefaultlocale()[0]
        if lang:
            code = lang.split("_")[0].split(".")[0].split("@")[0].lower()
            if code in _SUPPORTED_LANGS:
                return code
    except Exception:
        pass
    return _DEFAULT_LANG


def _load_translations() -> dict:
    """Загружает переводы для обнаруженного языка из translations/<lang>.json."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    for lang in (_detect_language(), _DEFAULT_LANG):
        path = os.path.join(base, "translations", f"{lang}.json")
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
    return {}


_TRANSLATIONS = _load_translations()


def _(text: str) -> str:
    """Возвращает перевод text из загруженных переводов, иначе сам text."""
    return _TRANSLATIONS.get(text, text)


# ---------------------------------------------------------------------------
# Настройки
# ---------------------------------------------------------------------------
SPONSORBLOCK_HOST = "sponsor.ajay.app"
YOUTUBE_HOST = "www.youtube.com"
BROWSE_URL = "/youtubei/v1/browse"
# protobuf-кодированные параметры вкладки «Видео» канала
VIDEOS_TAB_PARAMS = "EgZ2aWRlb3PyBgQKAjoA"
DEFAULT_PROXY = os.environ.get("SOCKS5_PROXY", "none")


# ---------------------------------------------------------------------------
# Форматирование
# ---------------------------------------------------------------------------
def fmt_time(seconds) -> str:
    """Форматирует количество секунд в формат ЧЧ:ММ:СС."""
    try:
        s = int(seconds)
    except (TypeError, ValueError):
        return "?"
    return f"{s // 3600:02d}:{(s // 60) % 60:02d}:{s % 60:02d}"


def sanitize_filename(name: str) -> str:
    """Убирает из имени файла недопустимые символы."""
    name = re.sub(r'[\\/:*?"<>|\n\r]', "_", name).strip()
    return name or "channel"



def resolve_cli_config(args: argparse.Namespace) -> ProgramConfig:
    """Применяет аргументы командной строки к настройкам из файла конфигурации.

    Приоритет: аргумент командной строки > файл конфигурации > переменная окружения.
    """
    config = load_config()
    if args.videos is not None:
        if args.videos == "all":
            config.pages = None
        else:
            try:
                config.pages = int(args.videos)
            except ValueError as exc:
                raise SystemExit(
                    _("Ошибка: --videos должно быть целым числом или 'all'")
                ) from exc
            if config.pages < 1:
                raise SystemExit(_("Ошибка: --videos должно быть >= 1"))
    if args.max_videos is not None:
        config.max_videos = args.max_videos
    if args.sleep is not None:
        config.sleep = args.sleep
    if args.proxy is not None:
        config.socks5 = args.proxy
    if args.categories is not None:
        config.categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    # Фолбэк на env для прокси, если он не задан ни в CLI, ни в конфиге
    any_proxy = (
        _proxy_url_is_set(config.http)
        or _proxy_url_is_set(config.https)
        or _proxy_url_is_set(config.socks5)
    )
    if args.proxy is None and not any_proxy:
        env = DEFAULT_PROXY
        if _proxy_url_is_set(env):
            config.socks5 = env
    return config


def main():
    """Точка входа: парсит аргументы командной строки и запускает обработку."""
    from gui.logic import run_detection

    ap = argparse.ArgumentParser(
        description=_("Находит видео YouTube-канала, содержащие рекламные блоки "
                      "(SponsorBlock API).")
    )
    ap.add_argument("channel", help=_("идентификатор канала (UC...) или его URL"))
    ap.add_argument(
        "-v", "--videos", default=None,
        help=_("сколько страниц вкладки «Видео» загружать (целое число) или 'all' — "
             "все видео канала (по умолчанию 1, ~30 видео)"),
    )
    ap.add_argument(
        "-n", "--max-videos", type=int, default=None,
        help=_("максимальное количество видео для проверки (по умолчанию все загруженные)"),
    )
    ap.add_argument(
        "--sleep", type=float, default=None,
        help=_("пауза между запросами к SponsorBlock в секундах (по умолчанию 0.2)"),
    )
    ap.add_argument(
        "--proxy", default=None,
        help=_(
            "SOCKS5-прокси (по умолчанию из файла конфигурации или env "
            "SOCKS5_PROXY, иначе без прокси), 'none' — без прокси"
        ),
    )
    ap.add_argument(
        "-o", "--output", default=".",
        help=_("каталог для сохранения результата (по умолчанию текущий каталог)"),
    )
    ap.add_argument(
        "--categories", default=None,
        help=_("комма-список категорий SponsorBlock для проверки (по умолчанию"
               "sponsor — рекламные блоки)"),
    )
    args = ap.parse_args()

    # --- Настройки: файл конфигурации + аргументы командной строки ---
    config = resolve_cli_config(args)
    client = HttpClient(config.to_proxy_config())
    result = run_detection(
        client, args.channel, config.pages, config.max_videos, config.categories, config.sleep
    )

    # --- Сохранение результата ---
    name = result["channel_name"] or result["channel_id"]
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{sanitize_filename(name)}.md"

    lines = [
        _("# {name} — видео с рекламными блоками").format(name=name),
        "",
        _("*Данные: SponsorBlock. Канал: `{channel_id}`. Проверено видео: {count}.*").format(
            channel_id=result["channel_id"], count=result["checked"]
        ),
        "",
        _("Найдено **{n}** видео с рекламными сегментами:").format(n=len(result["ad_videos"])),
        "",
    ]
    for i, (vid, title, segments) in enumerate(result["ad_videos"], 1):
        segs = []
        for seg in segments:
            if seg.get("segment") and len(seg["segment"]) == 2:
                segs.append(
                    f"start:{fmt_time(seg['segment'][0])} - end:{fmt_time(seg['segment'][1])}"
                )
        line = f"{i}. https://www.youtube.com/watch?v={vid}"
        if title:
            line += f" — {title}"
        if segs:
            line += _(" (сегменты: {segs})").format(segs=", ".join(segs))
        lines.append(line)
    lines.append("")

    out_path.write_text("\n".join(lines), encoding="utf-8")
    print(_("\nГотово. Результат сохранён в: {path}").format(path=out_path))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        main()
    else:
        from gui.app import run

        run()
