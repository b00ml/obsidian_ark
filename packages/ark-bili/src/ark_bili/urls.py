"""Recognise a Bilibili video reference: a BV number, a full link or a short link."""

import re
from dataclasses import dataclass
from urllib.parse import urlsplit

BVID = re.compile(r"BV[0-9A-Za-z]{10}")
VIDEO_HOST = "bilibili.com"  # also matches www.bilibili.com, m.bilibili.com
SHORT_HOSTS = ("b23.tv", "bili2233.cn")


class NotBilibiliError(ValueError):
    pass


@dataclass(frozen=True)
class VideoRef:
    """Either `bvid` is known, or `short_url` still has to be resolved to one."""

    bvid: str | None = None
    short_url: str | None = None


def _host_is(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def is_short_host(host: str) -> bool:
    return any(_host_is(host, h) for h in SHORT_HOSTS)


def bvid_in(text: str) -> str | None:
    match = BVID.search(text)
    return match.group(0) if match else None


def parse_video_ref(text: str) -> VideoRef:
    """Accept a bare BV number, a bilibili.com link, or a b23.tv / bili2233.cn short link.

    Anything else raises `NotBilibiliError`; in particular a BV-looking string inside an
    unrelated host's URL is rejected.
    """
    text = text.strip()
    if BVID.fullmatch(text):
        return VideoRef(bvid=text)
    parts = urlsplit(text if "://" in text else f"https://{text}")
    host = (parts.hostname or "").lower()
    if _host_is(host, VIDEO_HOST):
        bvid = bvid_in(parts.path)
        if bvid is None:
            raise NotBilibiliError(f"no BV number in the Bilibili link: {text}")
        return VideoRef(bvid=bvid)
    if is_short_host(host):
        return VideoRef(short_url=f"https://{host}{parts.path}")
    raise NotBilibiliError(f"not a Bilibili video link or BV number: {text}")
