"""Логика обнаружения рекламы AdDetect.

Содержит функции, выполняющие обнаружение рекламных вставок в видео канала:
получение списка видео (Innertube API YouTube), разрешение идентификатора
канала и проверка каждого видео через SponsorBlock API.

Используется GUI (gui/app.py). HTTP-клиент и константы берутся из ad_detect.
"""
import json
import re
import time
import urllib.parse
from typing import Any

from ad_detect import (
    BROWSE_URL,
    SPONSORBLOCK_HOST,
    VIDEOS_TAB_PARAMS,
    YOUTUBE_HOST,
    HttpClient,
    _,
)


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
# Main
# ---------------------------------------------------------------------------
def run_detection(
    client, channel_input, pages, max_videos, categories, sleep,
    on_progress=None, on_find=None,
):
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
        on_find — опциональный колбэк, вызываемый при обнаружении видео с рекламой;
            передаются (video_id, title). Если не задан, событие игнорируется.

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
            if on_find is not None:
                on_find(vid, title)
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
