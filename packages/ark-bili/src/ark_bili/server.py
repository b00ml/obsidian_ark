"""The MCP server: tools return text only and never write anything to disk."""

import json
from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_bili import api, transcript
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

    @mcp.tool()
    async def bili_transcript(url: str, page: int = 1) -> str:
        """Subtitle text of a Bilibili video (CC first, then AI), as `[M:SS] text` lines.

        `page` selects a part of a multi-part video. When no usable subtitle exists the
        result carries the reason and does not start any transcription."""
        try:
            ref = parse_video_ref(url)
        except NotBilibiliError as e:
            raise ToolError(str(e)) from e
        try:
            async with api.make_client(settings) as client:
                bvid = ref.bvid or await api.resolve_short_link(client, settings, ref.short_url)
                video = await api.view(client, settings, bvid)
                if not 1 <= page <= len(video["pages"]):
                    raise ToolError(f"page {page} does not exist: the video has {len(video['pages'])} page(s)")
                found = await transcript.fetch(client, settings, video, page)
        except api.UpstreamError as e:
            raise ToolError(str(e)) from e
        out = {"bvid": bvid, "page": page, "source": found.source}
        if found.transcript is not None:
            out["transcript"] = found.transcript
        else:
            out["failure"] = found.failure
            out["hint"] = transcript.HINT
        if found.notes:
            out["notes"] = found.notes
        return json.dumps(out, ensure_ascii=False, indent=2)

    return mcp
