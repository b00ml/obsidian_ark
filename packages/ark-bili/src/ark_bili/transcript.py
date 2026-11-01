"""Subtitles of one video page: CC first, then AI, with a check that the subtitle fits the video."""

import re
from dataclasses import dataclass, field
from functools import reduce
from pathlib import PurePosixPath
from urllib.parse import urlsplit

import httpx

from ark_bili import api
from ark_bili.config import Settings

CC_LANGS = ("zh-Hans", "zh-CN", "zh", "zh-Hant")  # human-made, trusted
AI_ATTEMPTS = 2
HINT = "可用 bili_transcribe_start 在本地转写音频"
LOGIN_EXPIRED = "登录态已过期：请重新登录 Bilibili 并更新 BILI_SESSDATA（以及 BILI_JCT、BILI_BUVID3），然后重启扩展"
GUEST_NOTE = "未配置登录态（游客）：AI 字幕可能不可用"

_TIMESTAMP = re.compile(r"\[(\d+):(\d+)(?::(\d+))?\]")
_KEYWORD = re.compile(r"[一-鿿]{2,}|[A-Za-z]{3,}")


@dataclass
class Result:
    source: str | None = None  # "CC" (human-made), "AI", or None when nothing usable was found
    transcript: str | None = None
    failure: str | None = None
    notes: list[str] = field(default_factory=list)


def format_subtitle(body: list[dict]) -> str:
    lines = []
    for item in body:
        seconds = int(item["from"])
        hours, rest = divmod(seconds, 3600)
        stamp = f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"
        lines.append(f"[{stamp}] {item['content']}")
    return "\n".join(lines)


def matches_video(title: str, transcript: str, duration: int) -> bool:
    """Reject a subtitle that obviously belongs to another video."""
    stamps = list(_TIMESTAMP.finditer(transcript))
    last = stamps[-1] if stamps else None
    if last and duration > 0:
        h, m, s = last.groups()
        seconds = int(h) * 60 + int(m) if s is None else int(h) * 3600 + int(m) * 60 + int(s)
        if seconds > duration * 2:
            return False
    keywords = _KEYWORD.findall(title)[:5]
    if not keywords:
        return True
    lowered = transcript.lower()
    return any(k.lower() in lowered for k in keywords)


async def _mixin_key(nav: dict) -> str:
    from bilibili_api.utils.network import OE  # the library's WBI table, pinned in pyproject

    def stem(url: str) -> str:
        return PurePosixPath(urlsplit(url).path).stem

    wbi_img = nav["data"]["wbi_img"]
    joined = stem(wbi_img["img_url"]) + stem(wbi_img["sub_url"])
    return reduce(lambda acc, i: acc + (joined[i] if i < len(joined) else ""), OE, "")[:32]


async def _subtitle_list(client: httpx.AsyncClient, settings: Settings, nav: dict, aid: int, cid: int) -> list[dict]:
    from bilibili_api.utils.network import _enc_wbi

    params = _enc_wbi({"aid": aid, "cid": cid}, await _mixin_key(nav))
    body = await api.get_json(client, f"{settings.root}/x/player/wbi/v2", params)
    if body.get("code") != 0:
        raise api.UpstreamError(f"Bilibili 拒绝了字幕列表请求：{body.get('message')} (code {body.get('code')})")
    return body["data"].get("subtitle", {}).get("subtitles", [])


async def _download(url: str) -> str:
    """Subtitle files are public; fetch them with a client that holds no credentials."""
    if url.startswith("//"):
        url = "https:" + url
    async with httpx.AsyncClient(headers=api.HEADERS, timeout=15, follow_redirects=True) as plain:
        body = await api.get_json(plain, url)
    return format_subtitle(body["body"])


async def fetch(client: httpx.AsyncClient, settings: Settings, video: dict, page: int) -> Result:
    result = Result()
    nav = await api.get_json(client, f"{settings.root}/x/web-interface/nav")
    logged_in = nav.get("code") == 0 and nav.get("data", {}).get("isLogin")
    expired = settings.has_login and not logged_in
    if not settings.has_login:
        result.notes.append(GUEST_NOTE)
    if expired:
        result.notes.append(LOGIN_EXPIRED)

    page_info = video["pages"][page - 1]
    aid, cid, duration = video["aid"], page_info["cid"], page_info["duration"]

    subtitles = await _subtitle_list(client, settings, nav, aid, cid)
    rejected = False
    cc = next((s for lan in CC_LANGS for s in subtitles if s["lan"] == lan), None)
    if cc:
        text = await _download(cc["subtitle_url"])
        if matches_video(video["title"], text, duration):
            result.source, result.transcript = "CC", text
            return result
        rejected = True

    for attempt in range(AI_ATTEMPTS):
        if attempt:  # the subtitle link can be stale or point at another video; ask again
            subtitles = await _subtitle_list(client, settings, nav, aid, cid)
        ai = next((s for s in subtitles if s["lan"].startswith("ai-")), subtitles[0] if subtitles else None)
        if ai is None:
            break
        text = await _download(ai["subtitle_url"])
        if matches_video(video["title"], text, duration):
            # Whatever is not an "ai-" language was made by a person.
            result.source, result.transcript = ("AI" if ai["lan"].startswith("ai-") else "CC"), text
            return result
        rejected = True

    if expired:
        result.failure = LOGIN_EXPIRED
    elif rejected:
        result.failure = "字幕与视频内容不匹配，已丢弃"
    else:
        result.failure = "该视频没有字幕（CC 与 AI 字幕均不可用）"
    return result
