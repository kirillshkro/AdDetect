"""Графический интерфейс AdDetect (tkinter, только стандартная библиотека).

Совмещает проверку канала через SponsorBlock API и сохраняет список найденных
видео с рекламными вставками. Логика обнаружения переиспользует
ad_detect.run_detection.
"""

import queue
import threading
from typing import Any

import tkinter as tk
from tkinter import messagebox, ttk

import ad_detect
from ad_detect import DEFAULT_PROXY, HttpClient, ProxyConfig, _
from config import load_config, ProgramConfig, save_config
from gui.dialogs import _DetectionSettingsDialog, _ProxySettingsDialog
from gui.logic import run_detection
from gui.result import _ResultDisplay
from gui.utils import (
    build_date,
    find_help_file,
    format_result,
    is_valid_channel_input,
)


# ---------------------------------------------------------------------------
# Окно
# ---------------------------------------------------------------------------
# pylint: disable=too-many-instance-attributes,too-few-public-methods
class App(_ResultDisplay):
    """Графический интерфейс AdDetect."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self._queue: queue.Queue = queue.Queue()
        self._running = False
        self._dirty = False
        self._link_ranges = []
        self._program_config: ProgramConfig = load_config()
        if not (
            self._program_config.http
            or self._program_config.https
            or self._program_config.socks5
        ):
            # Прокси не задан в файле конфигурации — используем переменную окружения
            env = DEFAULT_PROXY
            if env and env.lower() != "none":
                self._program_config.socks5 = env
        self._proxy_config = self._program_config.to_proxy_config()

        self.root.title("AdDetect")
        self.root.geometry("920x620")
        self.root.minsize(720, 460)

        self._build_menu()
        self._build_body()

        # Закрытие окна — по тому же сценарию, что и пункт «Выход»
        self.root.protocol("WM_DELETE_WINDOW", self._on_exit)

        self._set_status(_("Готово"))
        self._poll_queue()

    # ------------------------------------------------------------------
    # Меню
    # ------------------------------------------------------------------
    def _build_menu(self):
        menubar = tk.Menu(self.root)

        file_menu = tk.Menu(menubar, tearoff=0)
        file_menu.add_command(label=_("Открыть"), command=self._on_open)
        file_menu.add_command(label=_("Сохранить как"), command=self._on_save_as)
        file_menu.add_separator()
        file_menu.add_command(label=_("Выход"), command=self._on_exit)
        menubar.add_cascade(label=_("Файл"), menu=file_menu)

        settings_menu = tk.Menu(menubar, tearoff=0)
        settings_menu.add_command(label=_("Прокси"), command=self._on_proxy_settings)
        settings_menu.add_command(label=_("Обнаружение"), command=self._on_detection_settings)
        menubar.add_cascade(label=_("Настройки"), menu=settings_menu)

        help_menu = tk.Menu(menubar, tearoff=0)
        help_menu.add_command(label=_("Показать справку"), command=self._on_help)
        help_menu.add_command(label=_("О программе"), command=self._on_about)
        menubar.add_cascade(label=_("Справка"), menu=help_menu)

        self.root.config(menu=menubar)

    # ------------------------------------------------------------------
    # Главное окно
    # ------------------------------------------------------------------
    def _build_body(self):
        # Панель ввода
        top = ttk.Frame(self.root)
        top.pack(fill="x", padx=10, pady=(10, 5))

        ttk.Label(top, text=_("Канал (UC...) или URL")).pack(side="left")
        self.input_var = tk.StringVar()
        self.input_entry = ttk.Entry(top, textvariable=self.input_var, width=64)
        self.input_entry.pack(side="left", fill="x", expand=True, padx=6)
        self.input_entry.bind("<Return>", lambda e: self._on_run())
        self.input_entry.focus_set()

        self.run_btn = ttk.Button(top, text=_("Запустить"), command=self._on_run)
        self.run_btn.pack(side="right", padx=6)

        # Панель результата (только чтение)
        mid = ttk.Frame(self.root)
        mid.pack(fill="both", expand=True, padx=10, pady=5)

        self.text_widget = tk.Text(mid, wrap="word", state="disabled", height=20)
        scrollbar = tk.Scrollbar(mid, orient="vertical", command=self.text_widget.yview)
        self.text_widget.config(yscrollcommand=scrollbar.set)
        self.text_widget.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.text_widget.tag_config("link", foreground="blue", underline=True)
        self.text_widget.bind("<Button-1>", self._on_text_click)

        # Строка статуса
        self.status_var = tk.StringVar(value="")
        self.status_bar = ttk.Label(
            self.root, textvariable=self.status_var, anchor="w", relief="sunken"
        )
        self.status_bar.pack(fill="x", side="bottom")

    # ------------------------------------------------------------------
    # Запуск обнаружения
    # ------------------------------------------------------------------
    def _on_run(self):
        channel = self.input_var.get().strip()
        if not is_valid_channel_input(channel):
            messagebox.showwarning(_("Ошибка"), _("Введите корректный UC-идентификатор или URL"))
            return
        if self._running:
            return

        self._running = True
        self._dirty = False
        self._set_text("")
        self.run_btn.config(state="disabled")
        self._set_status(_("Выполняется..."))

        pages = self._program_config.pages
        max_videos = self._program_config.max_videos
        categories = self._program_config.categories
        sleep = self._program_config.sleep
        proxy = self._proxy_config

        thread = threading.Thread(
            target=self._worker,
            args=(channel, pages, max_videos, categories, sleep, proxy),
            daemon=True,
        )
        thread.start()

    # pylint: disable=too-many-arguments,too-many-positional-arguments
    def _worker(self, channel, pages, max_videos, categories, sleep, proxy):
        try:
            client = HttpClient(proxy)
            result = run_detection(
                client, channel, pages, max_videos, categories, sleep,
                on_progress=lambda msg: self._queue.put(("status", msg)),
                on_find=lambda vid, title: self._queue.put(("find", (vid, title))),
            )
            self._queue.put(("result", result))
        except SystemExit as e:
            msg = e.code if isinstance(e.code, str) else _("Ошибка")
            self._queue.put(("error", msg))
        except Exception as e:  # pylint: disable=broad-exception-caught
            self._queue.put(("error", str(e)))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self._queue.get_nowait()
                if kind == "status":
                    self._set_status(payload.strip())
                elif kind == "find":
                    self._append_found_video(payload)
                elif kind == "result":
                    self._show_result(payload)
                elif kind == "error":
                    self._on_error(payload)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _show_result(self, result):
        self._running = False
        self.run_btn.config(state="normal")
        self._set_text(format_result(result))
        self._dirty = True
        self._set_status(_("Готово"))

    def _on_error(self, message):
        self._running = False
        self.run_btn.config(state="normal")
        self._set_status(_("Ошибка"))
        messagebox.showerror(_("Ошибка"), message)

    # ------------------------------------------------------------------
    # Настройки
    # ------------------------------------------------------------------
    def _on_proxy_settings(self):
        _ProxySettingsDialog(self.root, self._proxy_config, self._apply_proxy_config)

    def _apply_proxy_config(self, config: ProxyConfig):
        self._proxy_config = config
        self._program_config.http = config.http or ""
        self._program_config.https = config.https or ""
        self._program_config.socks5 = config.socks5 or ""
        self._set_status(_("Настройки прокси применены"))
        self._save_program_config()

    def _on_detection_settings(self):
        _DetectionSettingsDialog(self.root, self._program_config, self._apply_detection_config)

    def _apply_detection_config(self, values: dict[str, Any]):
        self._program_config.pages = values["pages"]
        self._program_config.max_videos = values["max_videos"]
        self._program_config.categories = values["categories"]
        self._program_config.sleep = values["sleep"]
        self._set_status(_("Настройки обнаружения применены"))
        self._save_program_config()

    def _save_program_config(self) -> None:
        """Сохраняет текущие настройки программы в файл конфигурации (INI)."""
        try:
            save_config(self._program_config)
        except OSError as e:
            self._set_status(_("Не удалось сохранить настройки: {err}").format(err=e))

    # ------------------------------------------------------------------
    # Справка и выход
    # ------------------------------------------------------------------
    def _on_help(self):
        content = _("Вся информация о возможностях программы не найдена.")
        path = find_help_file()
        if path:
            content = path.read_text(encoding="utf-8")
        self._show_dialog(_("Справка"), content, width=720, height=460)

    def _on_about(self):
        content = "\n".join([
            "AdDetect",
            "",
            _("Версия: {version}").format(version=ad_detect.__version__),
            _("Дата сборки: {date}").format(date=build_date()),
            _("Автор: {author}").format(author=ad_detect.__author__),
        ])
        self._show_dialog(_("О программе"), content, width=420, height=200)

    def _show_dialog(self, title, content, width=600, height=400):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.geometry(f"{width}x{height}")
        dialog.resizable(True, True)
        text = tk.Text(dialog, wrap="word", state="disabled")
        text.pack(fill="both", expand=True, padx=10, pady=10)
        text.insert("1.0", content)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.wait_window()

    def _on_exit(self):
        if self._dirty:
            if messagebox.askyesno(_("Выход"), _("Вывод не сохранён. Сохранить результат?")):
                self._on_save_as()
        self.root.destroy()

    # ------------------------------------------------------------------
    # Статус
    # ------------------------------------------------------------------
    def _set_status(self, text: str):
        self.status_var.set(text)


def run():
    """Точка входа GUI."""
    try:
        root = tk.Tk()
    except tk.TclError as e:
        print(f"Не удалось инициализировать графический интерфейс: {e}")
        raise SystemExit(1) from e
    App(root)
    root.mainloop()
