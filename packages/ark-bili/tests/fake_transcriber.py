"""A stand-in for the Whisper pipeline, loaded by the extension via ARK_BILI_TRANSCRIBER.

Reports progress, then waits for the gate file the test opens before returning segments.
"""

import os
import time
from pathlib import Path

import fake_bilibili as fb


def transcribe(request, progress):
    if request.bvid == fb.BV_MISMATCH:
        raise RuntimeError("Whisper 未识别到有效文本")
    progress("转写中", 0.4)
    gate = Path(os.environ["ARK_FAKE_GATE"])
    while not gate.exists():
        time.sleep(0.05)
    if request.page == 2:
        return [{"from": 2, "content": "这是第 2 页的转写"}]
    return [{"from": 1.5, "content": "本地转写的第一句"}, {"from": 65, "content": "本地转写的第二句"}]
