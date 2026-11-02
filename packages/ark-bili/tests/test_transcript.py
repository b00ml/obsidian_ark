import json

import fake_bilibili as fb
from fake_bilibili import CREDENTIALS


def transcript(ext, url, **kwargs) -> dict:
    return json.loads(ext.text("bili_transcript", url=url, **kwargs))


def test_cc_subtitle_is_returned_with_timestamps_and_source(bili):
    result = transcript(bili, fb.BV_CC)

    assert result["source"] == "CC"
    assert result["bvid"] == fb.BV_CC
    assert result["transcript"] == "[0:01] 大家好，今天讲 Python\n[0:05] 先安装解释器"


def test_ai_subtitle_is_used_when_there_is_no_cc(bili):
    result = transcript(bili, fb.BV_AI)

    assert result["source"] == "AI"
    assert "[0:01] 欢迎来到 Python 入门" in result["transcript"]


def test_no_subtitle_reports_the_reason_and_points_to_local_transcription(bili):
    result = transcript(bili, fb.BV_NONE)

    assert result["source"] is None
    assert "transcript" not in result
    assert "没有字幕" in result["failure"]
    assert "bili_transcribe_start" in result["hint"]


def test_mismatched_ai_subtitle_is_rejected_and_falls_through(bili):
    result = transcript(bili, fb.BV_MISMATCH)

    assert result["source"] is None
    assert "红烧肉" not in json.dumps(result, ensure_ascii=False)
    assert "不匹配" in result["failure"]
    assert "bili_transcribe_start" in result["hint"]


def test_mismatched_cc_subtitle_is_rejected_and_the_ai_subtitle_is_used(bili):
    result = transcript(bili, fb.BV_CC_MISMATCH)

    assert result["source"] == "AI"
    assert "红烧肉" not in json.dumps(result, ensure_ascii=False)
    assert "欢迎来到 Python 入门" in result["transcript"]


def test_page_selects_the_subtitle_of_that_page(bili):
    first = transcript(bili, fb.BV_MULTI)
    second = transcript(bili, fb.BV_MULTI, page=2)

    assert first["page"] == 1 and "第一集的 Python 字幕" in first["transcript"]
    assert second["page"] == 2 and "第二集的 Python 字幕" in second["transcript"]


def test_page_out_of_range_is_an_error(bili):
    result = bili.call("bili_transcript", url=fb.BV_MULTI, page=3)

    assert result.is_error


def test_expired_login_is_reported_in_the_result(start_bili):
    expired = start_bili(env={**CREDENTIALS, "BILI_SESSDATA": "expired-sess-secret"})

    result = transcript(expired, fb.BV_AI)

    assert result["source"] is None
    assert "登录态已过期" in result["failure"]
    assert "BILI_SESSDATA" in result["failure"]


def test_guest_result_says_ai_subtitles_may_be_unavailable(start_bili):
    guest = start_bili()

    on_ai_only = transcript(guest, fb.BV_AI)
    on_cc = transcript(guest, fb.BV_CC)

    assert on_ai_only["source"] is None
    assert any("游客" in n and "AI 字幕" in n for n in on_ai_only["notes"])
    assert on_cc["source"] == "CC"  # CC works without login
    assert any("游客" in n for n in on_cc["notes"])


def test_logged_in_result_has_no_guest_note(bili):
    assert "notes" not in transcript(bili, fb.BV_CC)


def test_subtitle_download_does_not_carry_credentials(bili, upstream):
    transcript(bili, fb.BV_CC)

    downloads = [r for r in upstream.requests if r.path.startswith("/subs/")]
    assert downloads
    assert all("cookie" not in r.headers for r in downloads)
