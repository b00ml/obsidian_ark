"""The MCP server: tools return text only and never write anything to disk."""

import json
from urllib.parse import urlsplit

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_article.config import Settings
from ark_article.extract import NotAnArticle, extract

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def create_server(settings: Settings) -> MCPServer:
    mcp = MCPServer("ark-article")

    @mcp.tool()
    async def article_fetch(url: str) -> str:
        """Fetch a WeChat official-account article or a web page and return its body as clean
        Markdown with title, author, publish time and canonical link. Fails with a reason when
        the page needs a login, is blocked, or is not an article."""
        parts = urlsplit(url)
        target = f"{settings.root}{parts.path}" + (f"?{parts.query}" if parts.query else "") if settings.root else url
        async with httpx.AsyncClient(headers=HEADERS, timeout=30, follow_redirects=True) as client:
            response = await client.get(target)
        try:
            article = extract(response.text, url)
        except NotAnArticle as e:
            raise ToolError(str(e)) from e
        return json.dumps(
            {
                "title": article.title,
                "author": article.author,
                "published": article.published,
                "canonical_url": article.canonical_url,
                "markdown": article.markdown,
            },
            ensure_ascii=False,
            indent=2,
        )

    return mcp
