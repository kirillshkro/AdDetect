"""Результат обнаружения AdDetect: отображение в текстовом поле и работа с файлом.

Содержит миксин, который обеспечивает классу App отображение результата
(список найденных видео с рекламными вставками) в текстовом поле, отметку
ссылок, обработку кликов по ним, а также открытие и сохранение файла.
"""

import re
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox

from ad_detect import _
from gui.utils import index_to_tuple, offset_to_index


# pylint: disable=too-few-public-methods,no-member,attribute-defined-outside-init
class _ResultDisplay:
    """Отображение результата и работа с его файлами (миксин для App).

    Методы миксина опираются на атрибуты App (root, text_widget, _dirty,
    _link_ranges) и метод _set_status, определяемые в App.__init__ /
    App._build_body.
    """

    # Атрибуты App, используемые методами данного миксина.
    root: tk.Tk
    text_widget: tk.Text
    _dirty: bool
    _link_ranges: list[tuple[tuple[int, int], tuple[int, int], str]]

    # Метод App (секция «Статус»), вызываемый _on_save_as.
    def _set_status(self, text: str) -> None:
        raise NotImplementedError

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

    def _append_line(self, text: str) -> None:
        """Добавляет строку в текстовое поле, отмечает ссылки и прокручивает к концу."""
        self.text_widget.config(state="normal")
        self.text_widget.insert("end", text + "\n")
        self._mark_links()
        self.text_widget.config(state="disabled")
        self.text_widget.see("end")

    def _append_found_video(self, payload: tuple[str, str]) -> None:
        """Выводит в текстовое поле ссылку на найденное видео с рекламой."""
        vid, title = payload
        line = f"https://www.youtube.com/watch?v={vid}"
        if title:
            line += f" — {title}"
        self._append_line(line)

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
