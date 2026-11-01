"""The MCP server: tools return text only and never write anything to disk."""

import json
from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_bili import api
from ark_bili.config import Settings
from ark_bili.urls import NotBilibiliError, parse_video_ref

BEIJING = timezone(timedelta(hours=8))


def _meta(data: dict) -> dict:
    return {
        "bvid": data["bvid"],
        "title": data["title"],
        "author": data["owner"]["name"],
        "published": datetime.fromtimestamp(data["pubdate"], BEIJING).isoformat(),
        "duration_seconds": data["duration"],
        "description": data["desc"],
        "pages": [
            {"page": p["page"], "title": p["part"], "duration_seconds": p["duration"]} for p in data["pages"]
        ],
        "url": f"https://www.bilibili.com/video/{data['bvid']}",
    }


def create_server(settings: Settings) -> MCPServer:
    mcp = MCPServer("ark-bili")

    @mcp.tool()
    async def bili_meta(url: str) -> str:
        """Video info for a Bilibili link, b23 short link or BV number: BV number, title,
        uploader, publish time, duration, description, page list and canonical link."""
        try:
            ref = parse_video_ref(url)
        except NotBilibiliError as e:
            raise ToolError(str(e)) from e
        try:
            async with api.make_client(settings) as client:
                bvid = ref.bvid or await api.resolve_short_link(client, settings, ref.short_url)
                data = await api.view(client, settings, bvid)
        except api.UpstreamError as e:
            raise ToolError(str(e)) from e
        return json.dumps(_meta(data), ensure_ascii=False, indent=2)

    return mcp
