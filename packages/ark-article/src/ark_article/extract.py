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
    if not body:
        raise NotAnArticle("the page has no article body (js_content is missing)")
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


def extract(source: str, url: str) -> Article:
    tree = lxml_html.fromstring(source)
    return _wechat(tree, source, url)
