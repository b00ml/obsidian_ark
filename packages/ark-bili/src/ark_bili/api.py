"""Calls to the Bilibili web API. All HTTP goes through one httpx client against `Settings.root`."""

from urllib.parse import urlsplit

import httpx

from ark_bili.config import Settings
from ark_bili.urls import bvid_in

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://www.bilibili.com",
}


class UpstreamError(Exception):
    """Bilibili refused or could not be reached. The message is safe to show the user."""


def make_client(settings: Settings) -> httpx.AsyncClient:
    headers = dict(HEADERS)
    cookie = settings.cookie_header()
    if cookie:
        headers["Cookie"] = cookie
    return httpx.AsyncClient(headers=headers, timeout=15, follow_redirects=True)


async def get_json(client: httpx.AsyncClient, url: str, params: dict | None = None) -> dict:
    try:
        response = await client.get(url, params=params)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as e:
        # Only the exception type: httpx messages can carry the request URL.
        raise UpstreamError(f"cannot reach Bilibili ({type(e).__name__})") from None
    except ValueError:
        raise UpstreamError("Bilibili returned a response that is not JSON") from None


async def view(client: httpx.AsyncClient, settings: Settings, bvid: str) -> dict:
    """`/x/web-interface/view`: title, owner, pubdate, duration, description, pages."""
    body = await get_json(client, f"{settings.root}/x/web-interface/view", {"bvid": bvid})
    if body.get("code") != 0:
        raise UpstreamError(f"Bilibili cannot find video {bvid}: {body.get('message')} (code {body.get('code')})")
    return body["data"]


async def resolve_short_link(client: httpx.AsyncClient, settings: Settings, short_url: str) -> str:
    """Follow a b23.tv / bili2233.cn link and return the BV number it lands on.

    When the upstream root is overridden (tests), the short link's path is fetched from
    that root instead of the real short-link host.
    """
    url = f"{settings.root}{urlsplit(short_url).path}" if settings.root_overridden else short_url
    try:
        response = await client.get(url)
    except httpx.HTTPError as e:
        raise UpstreamError(f"cannot resolve the short link ({type(e).__name__})") from None
    # Redirect target first; some short links land on a page that only mentions the BV number.
    bvid = bvid_in(str(response.url)) or bvid_in(response.text[:20000])
    if bvid is None:
        raise UpstreamError("the short link did not lead to a Bilibili video")
    return bvid
