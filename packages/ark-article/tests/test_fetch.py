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


def test_blog_post_returns_clean_markdown_and_metadata(article):
    result = fetch(article, fa.BLOG_URL)

    assert result["title"] == "Python tips"
    assert result["author"] == "Alice Zhang"
    assert result["published"] == "2024-03-10T09:30:00+08:00"
    assert result["canonical_url"] == "https://blog.example.com/blog/python-tips"
    assert fa.BLOG_HEADING in result["markdown"]
    for paragraph in fa.BLOG_BODY:
        assert paragraph in result["markdown"]
    assert_clean(result["markdown"])


def fail(article, url):
    result = article.call("article_fetch", url=url)
    assert result.is_error
    text = result.content[0].text
    for page_text in ("请登录后查看", "当前环境异常", "Welcome", "Post one", *fa.NOISE):
        assert page_text not in text  # the reason never carries page text as if it were a body
    return text


def test_login_page_fails_with_a_reason_and_no_body(article):
    assert "登录" in fail(article, "https://members.example.com" + fa.LOGIN)


def test_wechat_verification_page_fails_as_anti_crawl(article):
    assert "反爬" in fail(article, "https://mp.weixin.qq.com" + fa.ANTIBOT)


def test_landing_page_is_not_an_article(article):
    assert "不是文章页" in fail(article, "https://example.com" + fa.HOMEPAGE)


def test_page_cut_off_by_a_login_wall_is_not_returned_as_an_article(article):
    assert "登录" in fail(article, "https://blog.example.com" + fa.PAYWALL)


def test_http_error_status_fails_with_the_status(article):
    assert "403" in fail(article, "https://example.com" + fa.FORBIDDEN)


def test_non_html_content_fails(article):
    assert "不是文章页" in fail(article, "https://example.com" + fa.PDF)


def test_unreachable_site_fails_without_the_url_in_the_reason(start_article, upstream):
    upstream.close()
    text = fail(start_article(), "https://example.com/gone")
    assert "无法访问" in text
    assert upstream.url not in text


def test_charset_from_the_response_header_is_honoured(article):
    result = fetch(article, "https://example.com" + fa.GBK)

    assert result["title"] == "编码测试"
    assert fa.GBK_TEXT in result["markdown"]


def test_requests_go_to_the_override_root_with_a_browser_user_agent(article, upstream):
    fetch(article, fa.BLOG_URL)

    assert [r.path for r in upstream.requests] == [fa.BLOG]
    assert "Mozilla" in upstream.requests[0].headers["user-agent"]


def test_publishes_only_article_fetch(article):
    assert [tool.name for tool in article.tools()] == ["article_fetch"]


def test_env_file_is_accepted(start_article):
    ext = start_article(env_file_text="ANYTHING=x\n")

    assert fetch(ext, fa.BLOG_URL)["title"] == "Python tips"


def test_missing_env_file_stops_the_extension_with_a_message(start_article, tmp_path):
    ext = start_article()
    ext.command += ["--env-file", str(tmp_path / "absent.env")]

    try:
        ext.call("article_fetch", url=fa.BLOG_URL)
    except Exception:
        pass
    assert "cannot read env file" in ext.log_text
