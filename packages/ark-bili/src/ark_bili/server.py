"""The MCP server: tools return text only and never write anything to disk."""

import json
from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from ark_bili import api, transcribe, transcript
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
    jobs = transcribe.Jobs()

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

    @mcp.tool()
    async def bili_transcribe_start(url: str, page: int = 1) -> str:
        """Start transcribing the audio of a Bilibili video on this machine and return a job id
        at once; poll `bili_transcribe_status`. Slow and CPU/GPU heavy: use it only when
        `bili_transcript` found no usable subtitle. Needs the optional `transcribe` dependencies.
        Jobs live in this extension process only and are lost when it exits."""
        unavailable = transcribe.unavailable_reason()
        if unavailable:
            raise ToolError(unavailable)
        try:
            ref = parse_video_ref(url)
        except NotBilibiliError as e:
            raise ToolError(str(e)) from e
        try:
            async with api.make_client(settings) as client:
                bvid = ref.bvid or await api.resolve_short_link(client, settings, ref.short_url)
                video = await api.view(client, settings, bvid)
        except api.UpstreamError as e:
            raise ToolError(str(e)) from e
        if not 1 <= page <= len(video["pages"]):
            raise ToolError(f"page {page} does not exist: the video has {len(video['pages'])} page(s)")
        request = transcribe.Request(
            bvid=bvid,
            page=page,
            url=f"https://www.bilibili.com/video/{bvid}?p={page}",
            duration_seconds=video["pages"][page - 1]["duration"],
            cookies=settings.cookies(),
        )
        job = jobs.start(request)
        out = {"job": job.id, "state": job.state, "bvid": bvid, "page": page, "note": transcribe.LOST_ON_EXIT}
        return json.dumps(out, ensure_ascii=False, indent=2)

    @mcp.tool()
    async def bili_transcribe_status(job: str) -> str:
        """Progress of a transcription job. When done it carries the timestamped full text
        (source 本地转写); when failed, the reason. Unknown ids (including jobs lost when the
        extension restarted) are an error."""
        try:
            found = jobs.get(job)
        except transcribe.UnknownJob as e:
            raise ToolError(str(e)) from e
        return json.dumps(found.report(), ensure_ascii=False, indent=2)

    return mcp
