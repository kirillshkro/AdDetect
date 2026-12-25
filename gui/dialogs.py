"""Диалоги настроек AdDetect (tkinter, только стандартная библиотека).

Содержит независимые диалоги настройки параметров: прокси и параметров
обнаружения. Каждый диалог получает родительское окно, текущую конфигурацию
и колбэк, которому передаётся результат при подтверждении.
"""

from typing import Any

import tkinter as tk
from tkinter import ttk

from ad_detect import _, ProxyConfig
from config import ProgramConfig
from gui.utils import validate_proxy_url


class _ProxySettingsDialog:
    """Диалог настроек прокси (HTTP, HTTPS, SOCKS5)."""

    _SCHEMES = {
        "http": ("http", "https"),
        "https": ("http", "https"),
        "socks5": ("socks5", "socks4"),
    }

    def __init__(self, parent: tk.Tk, config: ProxyConfig, on_apply):
        self.root = tk.Toplevel(parent)
        self.root.title(_("Настройки"))
        self.root.geometry("460x250")
        self.root.resizable(False, False)
        self.root.transient(parent)
        self.root.grab_set()
        self.root.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.on_apply = on_apply
        self._entries: dict[str, ttk.Entry] = {}
        self._errors: dict[str, tk.StringVar] = {}
        self._build(config)

    def _build(self, config: ProxyConfig):
        frame = ttk.Frame(self.root, padding=10)
        frame.pack(fill="both", expand=True)

        fields = [
            ("http", _("HTTP-прокси"), config.http or ""),
            ("https", _("HTTPS-прокси"), config.https or ""),
            ("socks5", _("SOCKS5-прокси"), config.socks5 or ""),
        ]
        for key, label, value in fields:
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=16).pack(side="left")
            entry = ttk.Entry(row, width=32)
            entry.insert(0, value)
            entry.pack(side="left", fill="x", expand=True, padx=6)
            self._entries[key] = entry
            error_var = tk.StringVar(value="")
            self._errors[key] = error_var
            ttk.Label(row, textvariable=error_var, foreground="red", anchor="w").pack(
                side="right", padx=6
            )
            entry.bind("<KeyRelease>", lambda e, k=key: self._validate(k))
            self._validate(key)

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text=_("Отмена"), command=self._on_cancel).pack(
            side="left", padx=4
        )
        ttk.Button(buttons, text=_("Применить"), command=self._on_apply).pack(
            side="left", padx=4
        )
        ttk.Button(buttons, text=_("Ок"), command=self._on_ok).pack(side="right", padx=4)

    def _validate(self, key: str) -> bool:
        value = self._entries[key].get().strip()
        error = validate_proxy_url(value, self._SCHEMES[key])
        self._errors[key].set(error)
        self._entries[key].configure(
            background="red" if error else "",
            foreground="white" if error else "",
        )
        return not error

    def validate_all(self) -> bool:
        """Проверяет все поля прокси; возвращает True, если все корректны."""
        return all(self._validate(key) for key in ("http", "https", "socks5"))

    def config(self) -> ProxyConfig:
        """Собирает конфигурацию прокси из заполненных полей."""
        def _get(key: str) -> str | None:
            return self._entries[key].get().strip() or None
        return ProxyConfig(
            http=_get("http"), https=_get("https"), socks5=_get("socks5")
        )

    def _on_ok(self):
        if self.validate_all():
            self.on_apply(self.config())
            self.root.destroy()

    def _on_apply(self):
        if self.validate_all():
            self.on_apply(self.config())

    def _on_cancel(self):
        self.root.destroy()


class _DetectionSettingsDialog:
    """Диалог параметров обнаружения (страницы, лимит видео, категории, пауза)."""

    def __init__(self, parent: tk.Tk, config: ProgramConfig, on_apply):
        self.root = tk.Toplevel(parent)
        self.root.title(_("Настройки"))
        self.root.geometry("460x300")
        self.root.resizable(False, False)
        self.root.transient(parent)
        self.root.grab_set()
        self.root.protocol("WM_DELETE_WINDOW", self._on_cancel)
        self.on_apply = on_apply
        self._entries: dict[str, ttk.Entry] = {}
        self._errors: dict[str, tk.StringVar] = {}
        self._build(config)

    def _build(self, config: ProgramConfig):
        frame = ttk.Frame(self.root, padding=10)
        frame.pack(fill="both", expand=True)

        fields = [
            ("pages", _("Число страниц"), "all" if config.pages is None else str(config.pages)),
            (
                "max_videos",
                _("Максимум видео"),
                "" if config.max_videos is None else str(config.max_videos),
            ),
            ("categories", _("Категории"), ", ".join(config.categories)),
            ("sleep", _("Пауза (сек)"), str(config.sleep)),
        ]
        for key, label, value in fields:
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=4)
            ttk.Label(row, text=label, width=16).pack(side="left")
            entry = ttk.Entry(row, width=32)
            entry.insert(0, value)
            entry.pack(side="left", fill="x", expand=True, padx=6)
            self._entries[key] = entry
            error_var = tk.StringVar(value="")
            self._errors[key] = error_var
            ttk.Label(row, textvariable=error_var, foreground="red", anchor="w").pack(
                side="right", padx=6
            )
            entry.bind("<KeyRelease>", lambda e, k=key: self._validate(k))
            self._validate(key)

        buttons = ttk.Frame(frame)
        buttons.pack(fill="x", pady=(12, 0))
        ttk.Button(buttons, text=_("Отмена"), command=self._on_cancel).pack(
            side="left", padx=4
        )
        ttk.Button(buttons, text=_("Применить"), command=self._on_apply).pack(
            side="left", padx=4
        )
        ttk.Button(buttons, text=_("Ок"), command=self._on_ok).pack(side="right", padx=4)

    def _validate(self, key: str) -> bool:
        value = self._entries[key].get().strip()
        error = self._validate_value(key, value)
        self._errors[key].set(error)
        self._entries[key].configure(
            background="red" if error else "",
            foreground="white" if error else "",
        )
        return not error

    def _validate_value(self, key: str, value: str) -> str:
        validators = {
            "pages": self._validate_pages,
            "max_videos": self._validate_max_videos,
            "categories": self._validate_categories,
            "sleep": self._validate_sleep,
        }
        return validators[key](value)

    def _validate_pages(self, value: str) -> str:
        if value.lower() == "all":
            return ""
        try:
            pages = int(value)
        except ValueError:
            return _("Введите число страниц или 'all'")
        return _("Число страниц должно быть >= 1") if pages < 1 else ""

    def _validate_max_videos(self, value: str) -> str:
        if value == "":
            return ""
        try:
            max_videos = int(value)
        except ValueError:
            return _("Введите целое число")
        return _("Число видео должно быть >= 1") if max_videos < 1 else ""

    def _validate_categories(self, value: str) -> str:
        categories = [c.strip() for c in value.split(",") if c.strip()]
        return _("Введите хотя бы одну категорию") if not categories else ""

    def _validate_sleep(self, value: str) -> str:
        try:
            sleep = float(value)
        except ValueError:
            return _("Введите паузу в секундах (число >= 0)")
        return _("Пауза должна быть >= 0") if sleep < 0 else ""

    def validate_all(self) -> bool:
        """Проверяет все поля параметров обнаружения; возвращает True при корректности."""
        return all(
            self._validate(key) for key in ("pages", "max_videos", "categories", "sleep")
        )

    def config(self) -> dict[str, Any]:
        """Собирает параметры обнаружения из заполненных полей."""
        pages_raw = self._entries["pages"].get().strip()
        pages: int | None = None if pages_raw.lower() == "all" else int(pages_raw)
        max_videos_raw = self._entries["max_videos"].get().strip()
        max_videos: int | None = int(max_videos_raw) if max_videos_raw else None
        categories = [
            c.strip() for c in self._entries["categories"].get().strip().split(",") if c.strip()
        ]
        sleep = float(self._entries["sleep"].get().strip())
        return {
            "pages": pages,
            "max_videos": max_videos,
            "categories": categories,
            "sleep": sleep,
        }

    def _on_ok(self):
        if self.validate_all():
            self.on_apply(self.config())
            self.root.destroy()

    def _on_apply(self):
        if self.validate_all():
            self.on_apply(self.config())

    def _on_cancel(self):
        self.root.destroy()
