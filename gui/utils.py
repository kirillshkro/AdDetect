"""Вспомогательные функции GUI AdDetect.

Валидация ввода канала, форматирование результатов обнаружения и утилиты
для работы с путями и датой сборки. Только стандартная библиотека.
"""
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

import ad_detect
from ad_detect import fmt_time, _


def is_valid_channel_input(value: str) -> bool:
    """Проверяет корректность ввода канала: UC-идентификатор или http(s) URL."""
    value = value.strip()
    if not value:
        return False
    # Чистый UC-идентификатор
    if re.fullmatch(r"UC[A-Za-z0-9_-]{22}", value):
        return True
    # URL с проверкой схемы
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def validate_proxy_url(value: str, schemes: tuple[str, ...]) -> str:
    """Валидирует URL прокси. Возвращает текст ошибки или пустую строку при успехе."""
    value = value.strip()
    if not value:
        return ""
    if "://" not in value:
        value = schemes[0] + "://" + value
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme not in schemes:
        return _("Некорректная схема прокси (ожидалось: {schemes})").format(
            schemes=", ".join(schemes)
        )
    if not parsed.hostname:
        return _("Не указан хост прокси")
    if parsed.port is None:
        return _("Не указан порт прокси")
    return ""


def project_root() -> Path:
    """Возвращает корень проекта (родитель каталога gui)."""
    if getattr(sys, "frozen", False):
        # sys._MEIPASS существует только в frozen-приложении PyInstaller
        meipass = getattr(sys, "_MEIPASS", "")
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def find_help_file() -> Path | None:
    """Находит файл с описанием возможностей (Features.md)."""
    path = project_root() / "Features.md"
    return path if path.is_file() else None


def build_date() -> str:
    """Дата сборки: mtime исполняемого файла (frozen) или исходного скрипта."""
    target = sys.executable if getattr(sys, "frozen", False) else ad_detect.__file__
    try:
        mtime = os.path.getmtime(target)
    except OSError:
        return "—"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime))


def format_result(result) -> str:
    """Форматирует результат обнаружения в читаемый текст со ссылками."""
    ad_videos = result["ad_videos"]
    if not ad_videos:
        return _("Реклама не найдена")
    lines = [
        _("Найдено **{n}** видео с рекламными сегментами:").format(n=len(ad_videos)),
        "",
    ]
    for vid, title, segments in ad_videos:
        segs = []
        for seg in segments:
            if seg.get("segment") and len(seg["segment"]) == 2:
                segs.append(
                    f"start:{fmt_time(seg['segment'][0])} - end:{fmt_time(seg['segment'][1])}"
                )
        url = f"https://www.youtube.com/watch?v={vid}"
        line = url
        if title:
            line += f" — {title}"
        if segs:
            line += _(" (сегменты: {segs})").format(segs=", ".join(segs))
        lines.append(line)
    return "\n".join(lines)


def offset_to_index(offset, lines):
    """Конвертирует глобальный символьный офсет текста в индекс 'line.col'."""
    remaining = offset
    for line_no, line in enumerate(lines, start=1):
        if remaining <= len(line):
            return f"{line_no}.{remaining}"
        remaining -= len(line) + 1
    return f"{len(lines)}.{len(lines[-1])}"


def index_to_tuple(index):
    """Конвертирует индекс 'line.col' в кортеж (int, int)."""
    line, col = index.split(".")
    return (int(line), int(col))
