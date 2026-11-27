"""The real transcription pipeline: yt-dlp downloads the audio, faster-whisper transcribes it.

Needs the optional `transcribe` dependencies; faster-whisper is imported only when a job
runs, so the extension starts and serves subtitles without it. Every job works in its own
temporary directory, deleted afterwards together with the cookies file.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from ark_bili.transcribe import Progress, Request

DOWNLOAD_TIMEOUT = 300
EMPTY_TEXT = "Whisper 未识别到有效文本"
CUDA_ERRORS = ("cublas", "cudnn", "dll", "cuda")

# `ark serve` runs under pythonw.exe and has no console. A console child started without this
# flag gets a new visible console window — yt-dlp and the ffmpeg it shells out to would each
# flash one during a transcription job.
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _env_text(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


_shim_dir: Path | None = None


def ensure_ffmpeg() -> None:
    """yt-dlp needs ffmpeg to extract audio: use the system one, else the bundled imageio-ffmpeg."""
    if shutil.which("ffmpeg"):
        return
    if importlib.util.find_spec("imageio_ffmpeg") is None:
        raise RuntimeError("找不到 ffmpeg：请安装 ffmpeg，或安装可选依赖组 transcribe（包含 imageio-ffmpeg）")
    import imageio_ffmpeg

    exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
    # yt-dlp looks for a binary named ffmpeg, which imageio's file is usually not.
    # A private directory (mkdtemp is owner-only): a predictable shared path in front of PATH could be planted.
    global _shim_dir
    if _shim_dir is None or not _shim_dir.is_dir():
        _shim_dir = Path(tempfile.mkdtemp(prefix="ark-bili-ffmpeg-"))
        shutil.copy2(exe, _shim_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg"))
        os.environ["PATH"] = str(_shim_dir) + os.pathsep + os.environ.get("PATH", "")


def cookies_file_text(cookies: dict[str, str]) -> str:
    """Netscape cookie file, the format yt-dlp reads."""
    lines = ["# Netscape HTTP Cookie File"]
    lines += [f".bilibili.com\tTRUE\t/\tTRUE\t2147483647\t{name}\t{value}" for name, value in cookies.items()]
    return "\n".join(lines) + "\n"


def download_audio(request: Request, workdir: Path) -> Path:
    base = [
        sys.executable, "-m", "yt_dlp", "--restrict-filenames", "--no-playlist", "--no-progress",
        "--add-header", "Referer:https://www.bilibili.com",
    ]  # fmt: skip
    if request.cookies:
        cookies = workdir / "cookies.txt"
        cookies.write_text(cookies_file_text(request.cookies), encoding="utf-8")
        base += ["--cookies", str(cookies)]
    attempts = [
        ["-x", "--audio-format", "mp3", "--audio-quality", "7"],
        ["-f", "bestaudio"],  # the conversion may fail; Whisper reads m4a as well
    ]
    last_error = ""
    for extra in attempts:
        command = [*base, *extra, "-o", str(workdir / "audio.%(ext)s"), request.url]
        try:
            # yt-dlp prints the video's own title, and that is usually not ASCII: decoding its
            # stderr with the machine's locale raises UnicodeDecodeError, which no `except` here
            # catches - a successful download would surface as a crash. `errors="replace"` keeps
            # the progress line readable instead of losing the whole call over one byte.
            done = subprocess.run(
                command, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=DOWNLOAD_TIMEOUT, creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired:
            last_error = f"下载音频超时（{DOWNLOAD_TIMEOUT} 秒）"
            continue
        audio = sorted(workdir.glob("audio.*"))
        if done.returncode == 0 and audio:
            return audio[0]
        output = (done.stderr or done.stdout).strip().splitlines()
        last_error = output[-1] if output else ""
    raise RuntimeError(f"下载音频失败：{last_error or '未知错误'}")


def _device() -> tuple[str, str]:
    forced = _env_text("BILI_WHISPER_DEVICE", "auto")
    if forced != "auto":
        return forced, "float16" if forced == "cuda" else "int8"
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0 and _cublas_loadable():
            return "cuda", "float16"
    except Exception:  # no usable CUDA runtime: fall back to the CPU
        pass
    return "cpu", "int8"


def _cublas_loadable():
    """ctranslate2 does not bundle cuBLAS: a CUDA device alone is not enough, and the
    missing DLL only surfaces as a job failure at the first inference, long after the
    device probe. Load it up front, so a machine with a GPU but no usable cuBLAS
    transcribes on the CPU instead of failing mid-run."""
    import sys

    if sys.platform != "win32":
        return True  # non-Windows CUDA setups ship cuBLAS through the driver/toolkit
    import ctypes

    for name in ("cublas64_12.dll", "cublas64_11.dll"):
        try:
            ctypes.WinDLL(name)
            return True
        except OSError:
            continue
    return False


def _segments(model, audio: Path, duration: int, progress: Progress, vad: bool) -> list[dict]:
    beam = int(_env_text("BILI_WHISPER_BEAM", "1"))
    segments, _ = model.transcribe(str(audio), language="zh", beam_size=beam, vad_filter=vad)
    out = []
    for seg in segments:  # a generator: the work happens while iterating
        text = seg.text.strip()
        if text:
            out.append({"from": seg.start, "content": text})
        if duration:
            progress("转写中", min(seg.end / duration, 0.99))
    return out


def _load_model(progress: Progress):
    from faster_whisper import WhisperModel

    name = _env_text("BILI_WHISPER_MODEL", "small")
    device, compute = _device()
    progress("加载模型", None)
    try:
        return WhisperModel(name, device=device, compute_type=compute)
    except Exception as e:
        if device == "cuda" and any(word in str(e).lower() for word in CUDA_ERRORS):
            return WhisperModel(name, device="cpu", compute_type="int8")
        raise


def transcribe(request: Request, progress: Progress) -> list[dict]:
    ensure_ffmpeg()
    workdir = Path(tempfile.mkdtemp(prefix="ark-bili-"))
    try:
        progress("下载音频", None)
        audio = download_audio(request, workdir)
        model = _load_model(progress)
        progress("转写中", 0.0)
        use_vad = _env_text("BILI_WHISPER_VAD", "1") != "0"
        out = _segments(model, audio, request.duration_seconds, progress, use_vad)
        if not out and use_vad:  # VAD can discard quiet speech entirely: retry once without it
            out = _segments(model, audio, request.duration_seconds, progress, False)
        if not out:
            raise RuntimeError(EMPTY_TEXT)
        return out
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
