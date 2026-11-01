import json

import fake_bilibili as fb
from ark_testkit import Response


def test_meta_by_bv_number_returns_video_info(bili):
    meta = json.loads(bili.text("bili_meta", url=fb.BV_CC))

    assert meta == {
        "bvid": fb.BV_CC,
        "title": fb.TITLE,
        "author": "测试UP",
        "published": "2024-05-01T08:00:00+08:00",
        "duration_seconds": 600,
        "description": "一个入门视频",
        "pages": [{"page": 1, "title": fb.TITLE, "duration_seconds": 600}],
        "url": f"https://www.bilibili.com/video/{fb.BV_CC}",
    }


def test_three_link_styles_give_the_same_bv_number(bili, upstream):
    upstream.route("/abcDEF", Response.redirect(f"https://www.bilibili.com/video/{fb.BV_CC}/?share_source=copy"))
    links = [
        fb.BV_CC,
        f"https://www.bilibili.com/video/{fb.BV_CC}/?p=1&vd_source=x",
        "https://b23.tv/abcDEF",
    ]
    bvids = [json.loads(bili.text("bili_meta", url=link))["bvid"] for link in links]

    assert bvids == [fb.BV_CC] * 3


def test_non_bilibili_link_is_an_error(bili):
    result = bili.call("bili_meta", url=f"https://example.com/video/{fb.BV_CC}")

    assert result.is_error
    assert "Bilibili" in result.content[0].text


def test_unknown_video_is_an_error_with_the_upstream_reason(bili):
    result = bili.call("bili_meta", url=fb.BV_GONE)

    assert result.is_error
    assert "啥都木有" in result.content[0].text
