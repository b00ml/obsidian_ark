"""Local transcription jobs. State lives in this process's memory only.

The real pipeline (yt-dlp + faster-whisper, see `asr.py`) needs the optional `transcribe`
extra. `ARK_BILI_TRANSCRIBER=module:function` replaces it with another function of the
same shape; tests use that so no model is ever downloaded.
"""

import importlib
import importlib.util
import os
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass

from ark_bili import transcript

TRANSCRIBER_ENV = "ARK_BILI_TRANSCRIBER"  # test-only override, "module:function"
EXTRA = "transcribe"
SOURCE = "本地转写"
LOST_ON_EXIT = "转写任务只保存在扩展进程的内存里，进程退出后任务会丢失，需要重新启动"
OPTIONAL_MODULES = {"faster_whisper": "faster-whisper", "yt_dlp": "yt-dlp"}


@dataclass(frozen=True)
class Request:
    bvid: str
    page: int
    url: str  # canonical link of the page, `?p=N` included
    duration_seconds: int
    cookies: dict[str, str]  # browser cookie names; empty for a guest


Progress = Callable[[str, float | None], None]  # (stage, fraction 0..1 or None when unknown)
# Returns segments as {"from": seconds, "content": text}, the shape `transcript.format_subtitle` takes.
Transcriber = Callable[[Request, Progress], list[dict]]


def unavailable_reason() -> str | None:
    """None when a transcriber can run; otherwise what to tell the user."""
    if os.environ.get(TRANSCRIBER_ENV):
        return None
    missing = [name for module, name in OPTIONAL_MODULES.items() if importlib.util.find_spec(module) is None]
    if not missing:
        return None
    return (
        f"本地转写不可用：未安装可选依赖 {', '.join(missing)}。"
        f"安装 ark-bili 的可选依赖组 {EXTRA}（例如 `uv sync --package ark-bili --extra {EXTRA}`）后重启扩展；"
        "CC 与 AI 字幕不受影响"
    )


def load_transcriber() -> Transcriber:
    override = os.environ.get(TRANSCRIBER_ENV)
    if override:
        module, _, name = override.partition(":")
        return getattr(importlib.import_module(module), name)
    from ark_bili import asr  # imports faster-whisper lazily, only once a job runs

    return asr.transcribe


KEEP_FINISHED = 20


@dataclass
class Job:
    id: str
    bvid: str
    page: int
    state: str = "running"  # running | done | failed
    stage: str = "排队中"
    fraction: float | None = None
    transcript: str | None = None
    failure: str | None = None

    def report(self) -> dict:
        out: dict = {"job": self.id, "state": self.state, "bvid": self.bvid, "page": self.page}
        if self.state == "running":
            out["progress"] = {"stage": self.stage, "fraction": self.fraction}
        elif self.state == "done":
            out["source"] = SOURCE
            out["transcript"] = self.transcript
        else:
            out["failure"] = self.failure
        out["note"] = LOST_ON_EXIT
        return out


class UnknownJob(Exception):
    pass


class Jobs:
    def __init__(self) -> None:
        self._jobs: dict[str, Job] = {}

    def start(self, request: Request) -> Job:
        job = Job(id=secrets.token_hex(4), bvid=request.bvid, page=request.page)
        finished = [j for j in self._jobs if self._jobs[j].state != "running"]
        for old in finished[: max(0, len(finished) - KEEP_FINISHED)]:  # oldest first; keeps the transcripts from piling up
            del self._jobs[old]
        self._jobs[job.id] = job
        # A daemon thread: the extension can exit while a long transcription is still running.
        threading.Thread(target=self._run, args=(job, request), daemon=True).start()
        return job

    def get(self, job_id: str) -> Job:
        try:
            return self._jobs[job_id]
        except KeyError:
            raise UnknownJob(f"未知的转写任务 {job_id}。{LOST_ON_EXIT}") from None

    def _run(self, job: Job, request: Request) -> None:
        def progress(stage: str, fraction: float | None) -> None:
            job.stage, job.fraction = stage, fraction

        try:
            segments = load_transcriber()(request, progress)
            job.transcript = transcript.format_subtitle(segments)
            job.state = "done"
        except Exception as e:  # any failure of the pipeline is reported through status
            job.failure = str(e) or type(e).__name__
            job.state = "failed"
