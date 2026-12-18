"""Графический интерфейс AdDetect (tkinter, только стандартная библиотека).

Совмещает проверку канала через SponsorBlock API и сохраняет список найденных
видео с рекламными вставками. Логика обнаружения переиспользует
ad_detect.run_detection.
"""

import queue
import re
import threading
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import ad_detect
from ad_detect import DEFAULT_PROXY, HttpClient, run_detection, _
from gui.utils import (
    build_date,
    find_help_file,
    format_result,
    is_valid_channel_input,
    index_to_tuple,
    offset_to_index,
)


# ---------------------------------------------------------------------------
# Окно
# ---------------------------------------------------------------------------
# pylint: disable=too-many-instance-attributes,too-few-public-methods
class App:
    """Графический интерфейс AdDetect."""

    def __init__(self, root: tk.Tk):
        self.root = root
        self._queue: queue.Queue = queue.Queue()
        self._running = False
        self._dirty = False
        self._link_ranges = []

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

        pages = 1
        max_videos = None
        categories = ["sponsor"]
        sleep = 0.2
        proxy = DEFAULT_PROXY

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

    def _set_text(self, text: str):
        self.text_widget.config(state="normal")
        self.text_widget.delete("1.0", "end")
        self.text_widget.insert("1.0", text)
        self._mark_links()
        self.text_widget.config(state="disabled")

    def _mark_links(self):
        """Отмечает URL в текстовом поле тегом 'link' (кликабельные)."""
        self._link_ranges = []
        text = self.text_widget.get("1.0", "end-1c")
        lines = text.split("\n")
        for match in re.finditer(r"https?://[^\s]+", text):
            start = offset_to_index(match.start(), lines)
            end = offset_to_index(match.end(), lines)
            self.text_widget.tag_add("link", start, end)
            self._link_ranges.append(
                (index_to_tuple(start), index_to_tuple(end), match.group(0))
            )

    def _on_text_click(self, event):
        try:
            index = self.text_widget.index(f"@{event.x}:{event.y}")
        except tk.TclError:
            return
        pos = index_to_tuple(index)
        for start, end, url in self._link_ranges:
            if start <= pos < end:
                webbrowser.open(url)
                return

    def _on_error(self, message):
        self._running = False
        self.run_btn.config(state="normal")
        self._set_status(_("Ошибка"))
        messagebox.showerror(_("Ошибка"), message)

    # ------------------------------------------------------------------
    # Файлы
    # ------------------------------------------------------------------
    def _on_open(self):
        path = filedialog.askopenfilename(
            parent=self.root,
            title=_("Открыть"),
            filetypes=[("Markdown files", "*.md"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8")
        except OSError as e:
            messagebox.showerror(_("Ошибка"), f"Не удалось открыть файл: {e}")
            return
        self._set_text(content)
        self._dirty = False

    def _on_save_as(self):
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title=_("Сохранить как"),
            defaultextension=".md",
            filetypes=[("Markdown files", "*.md"), ("All files", "*.*")],
        )
        if not path:
            return
        content = self.text_widget.get("1.0", "end").rstrip("\n")
        try:
            Path(path).write_text(content, encoding="utf-8")
        except OSError as e:
            messagebox.showerror(_("Ошибка"), f"Не удалось сохранить файл: {e}")
            return
        self._dirty = False
        self._set_status(_("Сохранено: {path}").format(path=path))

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
            if not messagebox.askyesno(_("Выход"), _("Вывод не сохранён. Сохранить результат?")):
                return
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
