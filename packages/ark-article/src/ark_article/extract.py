"""Turn a fetched page into a clean Markdown article plus metadata, or a reason it is not one."""

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urldefrag

import trafilatura
from lxml import html as lxml_html

BEIJING = timezone(timedelta(hours=8))


class NotAnArticle(Exception):
    """The page cannot give an article body. The message is safe to show the user."""


@dataclass
class Article:
    markdown: str
    title: str | None
    author: str | None
    published: str | None
    canonical_url: str


def _text(node) -> str:
    return re.sub(r"\s+", " ", node.text_content()).strip()


def _meta(tree, *names: str) -> str | None:
    for name in names:
        for node in tree.xpath(f'//meta[@property="{name}" or @name="{name}"]'):
            value = (node.get("content") or "").strip()
            if value:
                return value
    return None


def _canonical(tree, url: str) -> str:
    link = tree.xpath('//link[@rel="canonical"]/@href')
    found = _meta(tree, "og:url") or (link[0].strip() if link else None) or url
    return urldefrag(found).url


def _wechat(tree, source: str, url: str) -> Article:
    body = tree.xpath('//*[@id="js_content"]')
    fragment = lxml_html.tostring(body[0], encoding="unicode")
    markdown = trafilatura.extract(
        f"<html><body><article>{fragment}</article></body></html>",
        output_format="markdown",
        favor_recall=True,
        include_comments=False,
    )
    title_node = tree.xpath('//h1[contains(@class, "rich_media_title")]')
    title = _text(title_node[0]) if title_node else _meta(tree, "og:title")
    nickname = re.search(r'var nickname\s*=\s*"([^"]*)"', source)
    author = nickname.group(1) if nickname else _meta(tree, "og:article:author")
    ct = re.search(r'var ct\s*=\s*"(\d+)"', source)
    published = datetime.fromtimestamp(int(ct.group(1)), BEIJING).isoformat() if ct else None
    return Article(markdown or "", title, author, published, _canonical(tree, url))


MIN_CHARS = 80  # cleaned body shorter than this is not an article (a nav list, a form, a stub)
MIN_WECHAT_CHARS = 20

ANTI_BOT = ("环境异常", "完成验证后", "去验证", "请在微信客户端打开", "Just a moment", "Access denied", "captcha")
UNAVAILABLE = ("该内容已被发布者删除", "此内容因违规无法查看", "该内容已被删除", "内容无法查看")
LOGIN_WALL = ("登录后查看", "登录后阅读", "登录后可见", "登录后继续阅读", "成为会员继续阅读", "log in to read", "sign in to continue reading")

PUBLISHED_META = ("article:published_time", "og:article:published_time", "datePublished", "date", "pubdate")


def _blocked(tree, source: str) -> str | None:
    """The reason a page without a usable body is blocked, if one of the known signs is there."""
    if tree.xpath('//input[@type="password"]'):
        return "页面需要登录才能查看，已拒绝返回内容"
    if any(mark.lower() in source.lower() for mark in ANTI_BOT):
        return "页面被反爬或验证拦截，已拒绝返回内容"
    if any(mark in source for mark in UNAVAILABLE):
        return "文章已被删除或无法查看"
    return None


def _generic(tree, source: str, url: str) -> Article:
    markdown = trafilatura.extract(source, output_format="markdown", include_comments=False, favor_recall=True)
    meta = trafilatura.extract_metadata(source, default_url=url)
    heading = tree.xpath("//h1")
    published = next(filter(None, (_meta(tree, name) for name in PUBLISHED_META)), None) or (meta.date if meta else None)
    return Article(
        markdown or "",
        _meta(tree, "og:title") or (_text(heading[0]) if heading else None) or (meta.title if meta else None),
        _meta(tree, "author", "article:author", "og:article:author") or (meta.author if meta else None),
        published,
        _canonical(tree, url),
    )


def extract(source: str, url: str) -> Article:
    try:
        tree = lxml_html.fromstring(source)
    except (ValueError, lxml_html.etree.ParserError):
        raise NotAnArticle("不是文章页：页面没有可解析的内容") from None
    wechat = bool(tree.xpath('//*[@id="js_content"]'))
    article = _wechat(tree, source, url) if wechat else _generic(tree, source, url)
    body = article.markdown.strip()
    if len(re.sub(r"\s+", "", body)) < (MIN_WECHAT_CHARS if wechat else MIN_CHARS):
        raise NotAnArticle(_blocked(tree, source) or "不是文章页：没有找到足够的正文")
    if any(mark in body[-200:] for mark in LOGIN_WALL):
        raise NotAnArticle("页面需要登录才能阅读全文，只拿到前半段，已拒绝返回内容")
    article.markdown = body
    return article
