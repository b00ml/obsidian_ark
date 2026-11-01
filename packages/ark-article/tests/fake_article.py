"""Fixed article pages served by the fake upstream, one path per scenario.

Every page carries noise (navigation, scripts, an ad block, a footer) around the body;
tests assert the noise strings never reach the result. The extension fetches whatever
path of the link it is given from this server (see `ARK_ARTICLE_UPSTREAM`).
"""

from ark_testkit import FakeUpstream, Request, Response

WECHAT = "/s/wechat-ok"  # official-account style article
BLOG = "/blog/python-tips"  # plain blog post
LOGIN = "/members/secret"  # login wall in place of the article
ANTIBOT = "/s/wechat-blocked"  # WeChat's verification page
HOMEPAGE = "/"  # a landing page, not an article
PDF = "/files/paper.pdf"  # not HTML
FORBIDDEN = "/private"  # HTTP 403
PAYWALL = "/blog/half"  # first paragraph, then "log in to read the rest"
GBK = "/blog/gbk"  # served as GBK, charset only in the header

WECHAT_URL = "https://mp.weixin.qq.com/s/wechat-ok"
BLOG_URL = "https://blog.example.com/blog/python-tips"

# Strings that exist only in the noise around the articles.
NOISE = ["NAVNOISE首页登录注册", "SCRIPTNOISE", "ADNOISE限时优惠点击购买", "FOOTERNOISE版权所有", "STYLENOISE"]

WECHAT_CT = 1714521600  # 2024-05-01 08:00 at +08:00
WECHAT_BODY = ["今天分享三个 Python 小技巧，帮你少写很多重复代码。", "第一个技巧是列表推导式，它让循环更短、更好读。"]
BLOG_BODY = [
    "Virtual environments keep every project's dependencies apart from the others.",
    "Create one per project and never install packages into the system interpreter.",
]
BLOG_HEADING = "Why virtual environments matter"

WECHAT_HTML = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8">
<meta property="og:title" content="Python 三个小技巧">
<meta property="og:url" content="http://mp.weixin.qq.com/s?__biz=MzA1&amp;mid=2247&amp;idx=1&amp;sn=abc123#rd">
<title>Python 三个小技巧</title>
<style>.x{{}} /* STYLENOISE */</style>
<script>var nickname = "测试公众号"; var ct = "{WECHAT_CT}"; /* SCRIPTNOISE */</script>
</head><body>
<div class="nav">NAVNOISE首页登录注册</div>
<div id="img-content">
 <h1 class="rich_media_title" id="activity-name"> Python 三个小技巧 </h1>
 <div id="meta_content"><span class="rich_media_meta rich_media_meta_nickname"><a id="js_name">测试公众号</a></span>
 <em id="publish_time" class="rich_media_meta rich_media_meta_text">2024-05-01</em></div>
 <div class="rich_media_content" id="js_content" style="visibility: hidden;">
  <section><p>{WECHAT_BODY[0]}</p></section>
  <section><div><div><p>{WECHAT_BODY[1]}</p></div></div></section>
  <p><img data-src="https://mmbiz.example.com/pic.png" alt="配图"></p>
 </div>
</div>
<div class="ad">ADNOISE限时优惠点击购买</div>
<div class="footer">FOOTERNOISE版权所有</div>
<script>window.__SCRIPTNOISE = 1;</script>
</body></html>"""

BLOG_HTML = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Python tips | Example Blog</title>
<meta property="og:title" content="Python tips">
<meta name="author" content="Alice Zhang">
<meta property="article:published_time" content="2024-03-10T09:30:00+08:00">
<link rel="canonical" href="https://blog.example.com/blog/python-tips">
<style>/* STYLENOISE */</style>
<script>var SCRIPTNOISE = true;</script>
</head><body>
<nav><a href="/">NAVNOISE首页登录注册</a></nav>
<article>
 <h1>Python tips</h1>
 <p class="byline">By Alice Zhang</p>
 <h2>{BLOG_HEADING}</h2>
 <p>{BLOG_BODY[0]}</p>
 <p>{BLOG_BODY[1]}</p>
</article>
<div class="advertisement ad-banner">ADNOISE限时优惠点击购买</div>
<footer>FOOTERNOISE版权所有</footer>
</body></html>"""

LOGIN_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>登录 | 会员中心</title></head><body>
<nav>NAVNOISE首页登录注册</nav>
<form action="/login" method="post"><h1>请登录后查看</h1>
<input type="text" name="user"><input type="password" name="pwd"><button>登录</button></form>
</body></html>"""

ANTIBOT_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>验证</title></head><body>
<div class="weui-msg"><h2>环境异常</h2><p>当前环境异常，完成验证后即可继续访问。</p><a>去验证</a></div>
</body></html>"""

HOME_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Example</title></head><body>
<nav><a href="/a">首页</a><a href="/b">关于</a><a href="/c">联系</a></nav><h1>Welcome</h1>
<ul><li><a href="/p1">Post one</a></li><li><a href="/p2">Post two</a></li></ul></body></html>"""

PAYWALL_HTML = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>Half article</title></head><body>
<article><h1>Half article</h1>
<p>{BLOG_BODY[0]} {BLOG_BODY[1]} The second half of this text is only for members of the site.</p>
<div class="wall">登录后查看全文，或成为会员继续阅读</div></article></body></html>"""

GBK_TEXT = "中文网页的正文，用来确认字符集从响应头里识别出来，而不是出现乱码。" * 3
GBK_HTML = f"""<html><head><title>编码测试</title></head><body><article><h1>编码测试</h1><p>{GBK_TEXT}</p></article></body></html>"""


def install(fake: FakeUpstream) -> None:
    fake.route(WECHAT, Response.html(WECHAT_HTML))
    fake.route(BLOG, Response.html(BLOG_HTML))
    fake.route(LOGIN, Response.html(LOGIN_HTML))
    fake.route(ANTIBOT, Response.html(ANTIBOT_HTML))
    fake.route(HOMEPAGE, Response.html(HOME_HTML))
    fake.route(PDF, Response(200, b"%PDF-1.4 binary", {"Content-Type": "application/pdf"}))
    fake.route(FORBIDDEN, Response(403, b"forbidden"))
    fake.route(PAYWALL, Response.html(PAYWALL_HTML))
    fake.route(GBK, Response(200, GBK_HTML.encode("gbk"), {"Content-Type": "text/html; charset=gbk"}))
