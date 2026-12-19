#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ad_detect.py — определяет видео YouTube-канала, содержащие рекламные блоки,
используя API проекта SponsorBlock.

Скрипт принимает идентификатор канала (UC...) или его URL, получает список
видео канала и проверяет каждое видео через SponsorBlock API
(https://sponsor.ajay.app). Результат сохраняется в файл «<Название канала>.md»
в виде списка URL видео, содержащих рекламные сегменты.

Примеры:
    python3 ad_detect.py UCxxxxxxxxxxxxxxxxxxxxxx
    python3 ad_detect.py https://www.youtube.com/@YourChannel --videos 3
    python3 ad_detect.py https://www.youtube.com/@YourChannel --videos all

Скрипт работает только стандартной библиотекой Python; для обхода сети
используется встроенный SOCKS5-клиент.
"""

import argparse
import http.client
import json
import os
import re
import socket
import ssl
import struct
import sys
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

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
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
TIMEOUT = 30
DEFAULT_PROXY = os.environ.get("SOCKS5_PROXY", "none")


# ---------------------------------------------------------------------------
# SOCKS5-клиент (только стандартная библиотека)
# ---------------------------------------------------------------------------
class Socks5Client:
    """Минимальный клиент SOCKS5 для пробросов HTTPS-соединений."""

    def __init__(self, proxy_url: str | None, timeout: float = TIMEOUT):
        if proxy_url is None or not _proxy_url_is_set(proxy_url):
            raise ValueError(f"Неверный адрес SOCKS5-прокси: {proxy_url!r}")
        url = proxy_url.replace("socks5://", "").replace("socks5:", "")
        if "@" in url:
            url = url.split("@", 1)[1]
        host, _, port = url.rpartition(":")
        if not host or not port:
            raise ValueError(f"Неверный адрес SOCKS5-прокси: {proxy_url!r}")
        self.host = host
        self.port = int(port)
        self.timeout = timeout

    @staticmethod
    def _recv(sock: socket.socket, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("Соединение с прокси закрыто")
            data += chunk
        return data

    def connect(self, host: str, port: int) -> socket.socket:
        """Открывает соединение через SOCKS5-прокси к указанным host/port."""
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        try:
            # Приветствие: SOCKS5, один метод — NO_AUTH
            sock.sendall(b"\x05\x01\x00")
            resp = self._recv(sock, 2)
            if resp[0] != 0x05 or resp[1] != 0x00:
                raise ConnectionError(f"Ошибка аутентификации SOCKS5: {resp!r}")
            # Запрос соединения: ATYP=3 (доменное имя)
            name = host.encode("utf-8")
            req = b"\x05\x01\x00\x03" + bytes([len(name)]) + name + struct.pack("!H", port)
            sock.sendall(req)
            resp = self._recv(sock, 4)
            if resp[0] != 0x05 or resp[1] != 0x00:
                raise ConnectionError(f"Отказ SOCKS5: {resp!r}")
            atyp = resp[3]
            if atyp == 1:
                self._recv(sock, 4)
            elif atyp == 3:
                self._recv(sock, 1 + self._recv(sock, 1)[0])
            elif atyp == 4:
                self._recv(sock, 16)
            self._recv(sock, 2)  # порт
            return sock
        except Exception:
            sock.close()
            raise

    def tls_connect(self, host: str, port: int) -> socket.socket:
        """Устанавливает TLS-соединение поверх SOCKS5-прокси."""
        sock = self.connect(host, port)
        ctx = ssl.create_default_context()
        return ctx.wrap_socket(sock, server_hostname=host)


# ---------------------------------------------------------------------------
# Настройки прокси и клиент HTTP/HTTPS-прокси
# ---------------------------------------------------------------------------
@dataclass
class ProxyConfig:
    """Настройки прокси: HTTP, HTTPS и SOCKS5 (None — не задано)."""
    http: str | None = None
    https: str | None = None
    socks5: str | None = None


def _proxy_url_is_set(value: str | None) -> bool:
    """Проверяет, задан ли URL прокси (пустая строка или 'none' — не задан)."""
    return bool(value) and value.strip().lower() != "none"


class HttpProxyClient:
    """Клиент HTTP/HTTPS-прокси (HTTPS — через CONNECT-туннель)."""

    def __init__(self, proxy_url: str | None, timeout: float = TIMEOUT):
        if proxy_url is None or not _proxy_url_is_set(proxy_url):
            raise ValueError(f"Неверный адрес HTTP-прокси: {proxy_url!r}")
        url = re.sub(r"^https?://", "", proxy_url, flags=re.IGNORECASE)
        if "@" in url:
            url = url.split("@", 1)[1]
        host, _, port = url.rpartition(":")
        if not host or not port:
            raise ValueError(f"Неверный адрес HTTP-прокси: {proxy_url!r}")
        self.host = host
        self.port = int(port)
        self.timeout = timeout

    def connect(self, _host: str, _port: int) -> socket.socket:
        """Обычное соединение к прокси (для HTTP-запросов в абсолютной форме)."""
        return socket.create_connection((self.host, self.port), timeout=self.timeout)

    def tunnel(self, host: str, port: int) -> socket.socket:
        """CONNECT-туннель к host:port (для HTTPS)."""
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        try:
            request = (
                f"CONNECT {host}:{port} HTTP/1.1\r\n"
                f"Host: {host}:{port}\r\n\r\n"
            ).encode("utf-8")
            sock.sendall(request)
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = sock.recv(4096)
                if not chunk:
                    raise ConnectionError("Соединение с прокси закрыто")
                response += chunk
            first_line = response.split(b"\r\n", 1)[0].decode("utf-8", errors="replace")
            if not first_line.startswith("HTTP/1.1 200"):
                raise ConnectionError(f"Ошибка соединения с прокси: {first_line}")
            return sock
        except Exception:
            sock.close()
            raise

    def tls_connect(self, host: str, port: int) -> socket.socket:
        """Устанавливает TLS-соединение поверх CONNECT-туннеля."""
        sock = self.tunnel(host, port)
        ctx = ssl.create_default_context()
        return ctx.wrap_socket(sock, server_hostname=host)


# ---------------------------------------------------------------------------
# HTTP-клиент с поддержкой прокси
# ---------------------------------------------------------------------------
class HttpClient:
    """HTTP-клиент с поддержкой HTTP/HTTPS- и SOCKS5-прокси и переписыванием редиректов."""

    def __init__(self, proxy: ProxyConfig | str | None):
        if isinstance(proxy, str) or proxy is None:
            cfg = ProxyConfig(socks5=proxy)
        else:
            cfg = proxy
        self.timeout = TIMEOUT
        self._http_client = HttpProxyClient(cfg.http) if _proxy_url_is_set(cfg.http) else None
        self._https_client = HttpProxyClient(cfg.https) if _proxy_url_is_set(cfg.https) else None
        self._socks5_client = Socks5Client(cfg.socks5) if _proxy_url_is_set(cfg.socks5) else None

    def _proxy_for(self, scheme: str):
        """Возвращает клиент прокси для схемы запроса (или None)."""
        if scheme == "http":
            return self._http_client or self._socks5_client
        if scheme == "https":
            return self._https_client or self._socks5_client
        return self._socks5_client

    def _socket_for(self, host: str, port: int, scheme: str) -> socket.socket:
        proxy = self._proxy_for(scheme)
        if proxy is not None:
            if scheme == "https":
                return proxy.tls_connect(host, port)
            return proxy.connect(host, port)
        raw = socket.create_connection((host, port), timeout=self.timeout)
        if scheme == "https":
            return ssl.create_default_context().wrap_socket(raw, server_hostname=host)
        return raw

    def request(self, method: str, url: str, payload=None, retries: int = 3):
        """Выполняет HTTP(S)-запрос (с переписыванием редиректов).
        Возвращает (status, body_bytes)."""
        headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        if body:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(body))

        last_err = None
        for attempt in range(retries):
            try:
                return self._send_once(method, url, body, headers)
            except (OSError, ssl.SSLError, http.client.HTTPException) as e:
                last_err = e
                if attempt < retries - 1:
                    time.sleep(1 + attempt)
        raise RuntimeError(f"Не удалось выполнить запрос {url}: {last_err}")

    # pylint: disable=too-many-locals
    def _send_once(self, method: str, url: str, body: bytes | None, headers: dict):
        parsed = urllib.parse.urlparse(url)
        scheme = parsed.scheme
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query
        # следим за редиректами (до 5 раз)
        for _ in range(5):
            if not host:
                raise RuntimeError(f"Невалидный URL: {url}")
            proxy = self._proxy_for(scheme)
            # HTTP-запрос через HTTP-прокси: абсолютный URL в пути
            if proxy is not None and proxy is not self._socks5_client and scheme == "http":
                request_path = f"{scheme}://{host}:{port}{path}"
            else:
                request_path = path
            sock = self._socket_for(host, port, scheme)
            conn = http.client.HTTPConnection(host, port=port, timeout=self.timeout)
            conn.sock = sock
            conn.request(method, request_path, body=body, headers=dict(headers))
            resp = conn.getresponse()
            data = resp.read()
            conn.close()
            if resp.status not in (301, 302, 303, 307, 308):
                return resp.status, data
            location = resp.getheader("Location")
            if not location:
                return resp.status, data
            if location.startswith("//"):
                location = "https://" + location[2:]
            elif not location.startswith("http"):
                p = urllib.parse.urlparse(url)
                location = f"{p.scheme}://{p.netloc}{location}"
            url = location
            if resp.status in (301, 302, 303):
                method = "GET"
                body = None
                headers = {
                    k: v for k, v in headers.items() if k not in ("Content-Type", "Content-Length")
                }
            parsed = urllib.parse.urlparse(url)
            scheme = parsed.scheme
            host = parsed.hostname
            port = parsed.port or (443 if scheme == "https" else 80)
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
        raise RuntimeError(f"Слишком много редиректов для {url}")

    def get(self, url: str, retries: int = 3):
        """Выполняет GET-запрос и возвращает (status, body_bytes)."""
        return self.request("GET", url, None, retries=retries)

    def post_json(self, url: str, payload, retries: int = 3):
        """Выполняет POST-запрос с JSON-телом и возвращает (status, body_bytes)."""
        return self.request("POST", url, payload, retries=retries)


# ---------------------------------------------------------------------------
# Извлечение данных из ответов Innertube (API YouTube)
# ---------------------------------------------------------------------------
def extract_videos(node):
    """Рекursively извлекает пары (video_id, title) из ответа Innertube.

    Поддерживает и новый формат (lockupViewModel), и старый (videoRenderer).
    """
    videos = []

    def walk(o):
        if isinstance(o, dict):
            lv = o.get("lockupViewModel")
            if isinstance(lv, dict) and lv.get("contentId"):
                title = ""
                md = lv.get("metadata") or {}
                t = (md.get("lockupMetadataViewModel") or {}).get("title") or {}
                if isinstance(t, dict):
                    title = t.get("content") or ""
                videos.append((lv["contentId"], title))
            vr = o.get("videoRenderer")
            if isinstance(vr, dict) and vr.get("videoId"):
                title = (vr.get("title") or {}).get("content") or ""
                videos.append((vr["videoId"], title))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(node)
    return videos


def find_next_token(node):
    """Находит токен продолжения (для следующей страницы) в ответе Innertube."""

    def walk(o):
        if isinstance(o, dict):
            tok = (
                (o.get("continuationItemRenderer") or {})
                .get("continuationEndpoint", {})
                .get("continuationCommand", {})
                .get("token")
            )
            if tok:
                return tok
            for v in o.values():
                r = walk(v)
                if r:
                    return r
        elif isinstance(o, list):
            for v in o:
                r = walk(v)
                if r:
                    return r
        return None

    return walk(node)


def page_videos(data: dict):
    """Возвращает список (video_id, title) для одной страницы видео канала."""
    # Продолжения страниц: appendContinuationItemsAction
    if "onResponseReceivedActions" in data:
        for action in data["onResponseReceivedActions"]:
            items = (action.get("appendContinuationItemsAction") or {}).get(
                "continuationItems"
            )
            if items:
                return extract_videos(items)
        return []
    # Первая страница: вкладка «Видео» канала
    bc = (data.get("contents") or {}).get("twoColumnBrowseResultsRenderer") or {}
    for tab in bc.get("tabs", []):
        tr = tab.get("tabRenderer") or {}
        if tr.get("title") == "Videos" and tr.get("content"):
            return extract_videos(tr["content"])
    # Запасной вариант: ищем везде в содержимом страницы
    return extract_videos(bc)


# ---------------------------------------------------------------------------
# Определение идентификатора канала
# ---------------------------------------------------------------------------
def resolve_channel_id(client: HttpClient, user_input: str) -> str:
    """Принимает UC-идентификатор или URL канала и возвращает UC-идентификатор."""
    user_input = user_input.strip()

    # Чистый UC-идентификатор
    m = re.fullmatch(r"UC[A-Za-z0-9_-]{22}", user_input)
    if m:
        return m.group(0)

    # URL вида https://www.youtube.com/channel/UC...
    m = re.search(r"youtube\.com/channel/(UC[A-Za-z0-9_-]{22})", user_input)
    if m:
        return m.group(1)

    # URL с хендлом (@...) или /c/Name — решаем через страницу канала
    m = re.search(r"youtube\.com/@([A-Za-z0-9_.]+)", user_input)
    if m:
        page_url = f"https://{YOUTUBE_HOST}/@{m.group(1)}"
    else:
        m = re.search(r"youtube\.com/c/([^/?#]+)", user_input)
        if m:
            page_url = f"https://{YOUTUBE_HOST}/c/{m.group(1)}"
        else:
            raise SystemExit(
                _("Ошибка: не удалось определить канал из {user_input}").format(
                    user_input=repr(user_input)
                )
            )

    status, data = client.get(page_url)
    if status != 200:
        raise SystemExit(
            _("Ошибка: не удалось загрузить страницу канала (HTTP {status})").format(status=status)
        )
    html = data.decode("utf-8", "replace")

    m = re.search(r"var ytInitialData = ({.*?});\s*\n", html, re.S) or re.search(
        r"ytInitialData = ({.*?});", html
    )
    if not m:
        raise SystemExit(
            _("Ошибка: на странице канала нет ytInitialData (возможно, страница заблокирована)")
        )
    page_data = json.loads(m.group(1))
    channel_url = (
        (page_data.get("metadata") or {}).get("channelMetadataRenderer", {}).get("channelUrl") or ""
    )
    m = re.search(r"channel/(UC[A-Za-z0-9_-]{22})", channel_url)
    if not m:
        raise SystemExit(_("Ошибка: не удалось найти идентификатор канала на странице канала"))
    return m.group(1)


# ---------------------------------------------------------------------------
# SponsorBlock API
# ---------------------------------------------------------------------------
def check_sponsor(client: HttpClient, video_id: str, categories: list[str]):
    """Возвращает список сегментов (dict) или None, если рекламных блоков нет."""
    url = (
        f"https://{SPONSORBLOCK_HOST}/api/skipSegments"
        f"?videoID={video_id}&categories={urllib.parse.quote(json.dumps(categories))}"
    )
    status, data = client.get(url)
    if status == 200:
        return json.loads(data.decode("utf-8"))
    if status == 404:
        return None
    raise RuntimeError(f"SponsorBlock вернул HTTP {status} для видео {video_id}")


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


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def run_detection(client, channel_input, pages, max_videos, categories, sleep, on_progress=None):
    """Выполняет полное обнаружение рекламы для канала.

    Аргументы:
        client — HttpClient.
        channel_input — UC-идентификатор или URL канала.
        pages — число страниц вкладки «Видео» (None — все видео канала).
        max_videos — максимум видео для проверки (None — все загруженные).
        categories — список категорий SponsorBlock.
        sleep — пауза между запросами к SponsorBlock в секундах.
        on_progress — опциональный колбэк для вывода прогресса; если не задан,
            сообщения пишутся в stdout.

    Возвращает dict с ключами:
        channel_id — UC-идентификатор канала;
        channel_name — название канала (может быть пустым);
        videos — список кортежей (video_id, title);
        ad_videos — список кортежей (video_id, title, segments);
        checked — количество проверенных видео.
    """
    def report(msg):
        if on_progress is not None:
            on_progress(msg)
        else:
            print(msg, flush=True)

    channel_id = resolve_channel_id(client, channel_input)
    report(_("Канал: {channel}").format(channel=channel_input))
    report(_("UC-идентификатор: {channel_id}").format(channel_id=channel_id))

    # --- Загрузка списка видео канала ---
    videos: list[tuple[str, str]] = []
    next_token = None
    channel_name = ""

    page = 1
    while True:
        if pages is not None and page > pages:
            break
        payload: dict[str, Any] = {
            "context": {
                "client": {
                    "clientName": "WEB",
                    "clientVersion": "2.20260101.00.15",
                    "lang": "en",
                    "territory": "US",
                }
            }
        }
        if page == 1:
            payload["browseId"] = channel_id
            payload["params"] = VIDEOS_TAB_PARAMS
        else:
            if not next_token:
                report(_("Больше страниц нет, останавливаюсь."))
                break
            payload["continuation"] = next_token

        status, data = client.post_json(f"https://{YOUTUBE_HOST}{BROWSE_URL}", payload)
        if status != 200:
            raise SystemExit(
                _("Ошибка: YouTube вернул HTTP {status} при загрузке видео канала").format(
                    status=status
                )
            )
        data = json.loads(data.decode("utf-8", "replace"))

        if page == 1:
            channel_name = (
                (data.get("metadata") or {}).get("channelMetadataRenderer", {}).get("title") or ""
            )

        page_vids = page_videos(data)
        if not page_vids:
            report(_("Видео на странице не найдено, останавливаюсь."))
            break

        # Убираем дубликаты, сохраняя порядок
        seen = {v[0] for v in videos}
        for vid, title in page_vids:
            if vid not in seen:
                seen.add(vid)
                videos.append((vid, title))

        if max_videos and len(videos) >= max_videos:
            videos = videos[: max_videos]
            break

        next_token = find_next_token(data)
        report(_("Страница {page}: найдено видео на странице: {on_page} (всего: {total})").format(
            page=page, on_page=len(page_vids), total=len(videos)
        ))
        page += 1

    if not videos:
        raise SystemExit(_("Ошибка: список видео канала пуст"))

    # --- Проверка видео через SponsorBlock ---
    report(_("\nПроверяю {count} видео через SponsorBlock...").format(count=len(videos)))
    ad_videos: list[tuple[str, str, list]] = []
    for i, (vid, title) in enumerate(videos, 1):
        try:
            segments = check_sponsor(client, vid, categories)
        except Exception as e:
            report(
                _("[{i}/{count}] {vid} — ошибка: {err}").format(
                    i=i, count=len(videos), vid=vid, err=e
                )
            )
            continue
        if segments:
            report(
                _("[{i}/{count}] {vid} — реклама найдена ({n} сегмент(ов))").format(
                    i=i, count=len(videos), vid=vid, n=len(segments)
                )
            )
            ad_videos.append((vid, title, segments))
        else:
            report(_("[{i}/{count}] {vid} — без рекламы").format(i=i, count=len(videos), vid=vid))
        if i < len(videos):
            time.sleep(sleep)

    return {
        "channel_id": channel_id,
        "channel_name": channel_name,
        "videos": videos,
        "ad_videos": ad_videos,
        "checked": len(videos),
    }


def main():
    """Точка входа: парсит аргументы командной строки и запускает обработку."""
    ap = argparse.ArgumentParser(
        description=_("Находит видео YouTube-канала, содержащие рекламные блоки "
                      "(SponsorBlock API).")
    )
    ap.add_argument("channel", help=_("идентификатор канала (UC...) или его URL"))
    ap.add_argument(
        "-v", "--videos", default="1",
        help=_("сколько страниц вкладки «Видео» загружать (целое число) или 'all' — "
             "все видео канала (по умолчанию 1, ~30 видео)"),
    )
    ap.add_argument(
        "-n", "--max-videos", type=int, default=None,
        help=_("максимальное количество видео для проверки (по умолчанию все загруженные)"),
    )
    ap.add_argument(
        "--sleep", type=float, default=0.2,
        help=_("пауза между запросами к SponsorBlock в секундах (по умолчанию 0.2)"),
    )
    ap.add_argument(
        "--proxy", default=DEFAULT_PROXY,
        help=_(
            "SOCKS5-прокси (по умолчанию из env SOCKS5_PROXY, "
            "иначе без прокси), 'none' — без прокси"
        ),
    )
    ap.add_argument(
        "-o", "--output", default=".",
        help=_("каталог для сохранения результата (по умолчанию текущий каталог)"),
    )
    ap.add_argument(
        "--categories", default="sponsor",
        help=_("комма-список категорий SponsorBlock для проверки (по умолчанию"
               "sponsor — рекламные блоки)"),
    )
    args = ap.parse_args()

    if args.videos == "all":
        pages = None  # все видео канала
    else:
        try:
            pages = int(args.videos)
        except ValueError as exc:
            raise SystemExit(_("Ошибка: --videos должно быть целым числом или 'all'")) from exc
        if pages < 1:
            raise SystemExit(_("Ошибка: --videos должно быть >= 1"))

    categories = [c.strip() for c in args.categories.split(",") if c.strip()]
    client = HttpClient(args.proxy)

    result = run_detection(client, args.channel, pages, args.max_videos, categories, args.sleep)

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
