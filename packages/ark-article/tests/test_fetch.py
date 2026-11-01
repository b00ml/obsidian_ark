import json

import fake_article as fa


def fetch(article, url):
    return json.loads(article.text("article_fetch", url=url))


def assert_clean(markdown):
    for noise in fa.NOISE:
        assert noise not in markdown


def test_wechat_article_returns_clean_markdown_and_metadata(article):
    result = fetch(article, fa.WECHAT_URL)

    assert result["title"] == "Python 三个小技巧"
    assert result["author"] == "测试公众号"
    assert result["published"] == "2024-05-01T08:00:00+08:00"
    assert result["canonical_url"] == "http://mp.weixin.qq.com/s?__biz=MzA1&mid=2247&idx=1&sn=abc123"
    for paragraph in fa.WECHAT_BODY:
        assert paragraph in result["markdown"]
    assert_clean(result["markdown"])
