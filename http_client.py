"""HTTP-клиент AdDetect с поддержкой прокси (только стандартная библиотека).

Содержит SOCKS5- и HTTP/HTTPS-прокси-клиенты, конфигурацию прокси и универсальный
HTTP-клиент с переписыванием редиректов. Используется ad_detect (CLI) и
gui/logic.py (обнаружение рекламы).
"""
import http.client
import json
import re
import socket
import ssl
import struct
import time
import urllib.parse
from dataclasses import dataclass

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
TIMEOUT = 30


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
