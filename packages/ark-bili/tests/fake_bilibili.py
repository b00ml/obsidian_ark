"""Fixed Bilibili responses served by the fake upstream.

One BV number per scenario, so a test picks its scenario by the video it asks for.
Login state follows the Cookie header: no SESSDATA is a guest, a SESSDATA starting
with "expired" is a login that Bilibili no longer honours, anything else is valid.
AI subtitles are shown only to valid logins, as on the real site.
"""

from ark_testkit import FakeUpstream, Request, Response

BV_CC = "BV1ccsub0001"  # CC and AI subtitles
BV_AI = "BV1aisub0001"  # AI subtitle only
BV_NONE = "BV1nosub0001"  # no subtitle at all
BV_MISMATCH = "BV1missub001"  # the AI subtitle belongs to another video
BV_CC_MISMATCH = "BV1ccmis0001"  # the CC subtitle belongs to another video; the AI one fits
BV_MULTI = "BV1multip001"  # two pages, each with its own CC subtitle
BV_GONE = "BV1gone00001"  # the view API answers with an error

# Credentials the tests give the extension; none may ever show up in its output.
CREDENTIALS = {"BILI_SESSDATA": "sess-secret-123", "BILI_JCT": "jct-secret-456", "BILI_BUVID3": "buvid-secret-789"}

TITLE = "Python 入门教程"
PUBDATE = 1714521600  # 2024-05-01 08:00 at +08:00
ALL_BVS = [BV_CC, BV_AI, BV_NONE, BV_MISMATCH, BV_CC_MISMATCH, BV_MULTI]


def _cookie(request: Request) -> dict[str, str]:
    pairs = (item.strip().partition("=") for item in request.headers.get("cookie", "").split(";"))
    return {key: value for key, _, value in pairs if key}


def _login(request: Request) -> str:
    sessdata = _cookie(request).get("SESSDATA")
    if sessdata is None:
        return "guest"
    return "expired" if sessdata.startswith("expired") else "valid"


CIDS = {BV_CC: 1001, BV_AI: 1002, BV_NONE: 1003, BV_MISMATCH: 1004, BV_CC_MISMATCH: 1006, BV_MULTI: 1005}
MULTI_CIDS = [9001, 9002]


def _pages(bvid: str) -> list[dict]:
    if bvid == BV_MULTI:
        return [
            {"cid": cid, "page": n, "part": f"第{n}集", "duration": 300}
            for n, cid in enumerate(MULTI_CIDS, start=1)
        ]
    return [{"cid": CIDS[bvid], "page": 1, "part": TITLE, "duration": 600}]


def _subtitle_json(*contents: str) -> dict:
    return {"body": [{"from": 1.5 + 4 * i, "to": 4 + 4 * i, "content": text} for i, text in enumerate(contents)]}


SUBTITLES = {
    "cc": _subtitle_json("大家好，今天讲 Python", "先安装解释器"),
    "ai": _subtitle_json("欢迎来到 Python 入门", "我们从变量开始"),
    "wrong": _subtitle_json("今天教大家做红烧肉", "先把五花肉切块"),
    "cc-p1": _subtitle_json("第一集的 Python 字幕"),
    "cc-p2": _subtitle_json("第二集的 Python 字幕"),
}


def install(upstream: FakeUpstream) -> None:
    def sub(name: str, lan: str) -> dict:
        return {"lan": lan, "subtitle_url": f"{upstream.url}/subs/{name}.json"}

    def view(request: Request) -> Response:
        bvid = request.query.get("bvid", "")
        if bvid == BV_GONE or bvid not in ALL_BVS:
            return Response.json({"code": -404, "message": "啥都木有", "data": None})
        return Response.json(
            {
                "code": 0,
                "message": "0",
                "data": {
                    "bvid": bvid,
                    "aid": 4242,
                    "title": TITLE,
                    "desc": "一个入门视频",
                    "pubdate": PUBDATE,
                    "duration": sum(p["duration"] for p in _pages(bvid)),
                    "owner": {"name": "测试UP"},
                    "pages": _pages(bvid),
                },
            }
        )

    def nav(request: Request) -> Response:
        # Like the real site: wbi_img is always present, a non-logged-in caller gets code -101.
        wbi_img = {
            "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084941338484aae1ad9425b84077c.png",
            "sub_url": "https://i0.hdslb.com/bfs/wbi/4932caff0ff746eab6f01bf08b70ac45.png",
        }
        if _login(request) != "valid":
            return Response.json({"code": -101, "message": "账号未登录", "data": {"isLogin": False, "wbi_img": wbi_img}})
        return Response.json({"code": 0, "data": {"isLogin": True, "wbi_img": wbi_img}})

    def player(request: Request) -> Response:
        if "w_rid" not in request.query or "wts" not in request.query:
            return Response.json({"code": -403, "message": "unsigned request", "data": None})
        by_cid = {
            CIDS[BV_CC]: [sub("cc", "zh-CN"), sub("ai", "ai-zh")],
            CIDS[BV_AI]: [sub("ai", "ai-zh")],
            CIDS[BV_NONE]: [],
            CIDS[BV_MISMATCH]: [sub("wrong", "ai-zh")],
            CIDS[BV_CC_MISMATCH]: [sub("wrong", "zh-CN"), sub("ai", "ai-zh")],
            MULTI_CIDS[0]: [sub("cc-p1", "zh-CN")],
            MULTI_CIDS[1]: [sub("cc-p2", "zh-CN")],
        }
        subtitles = by_cid[int(request.query["cid"])]
        if _login(request) != "valid":
            subtitles = [s for s in subtitles if not s["lan"].startswith("ai-")]
        return Response.json({"code": 0, "message": "0", "data": {"subtitle": {"subtitles": subtitles}}})

    upstream.route("/x/web-interface/view", view)
    upstream.route("/x/web-interface/nav", nav)
    upstream.route("/x/player/wbi/v2", player)
    for name, body in SUBTITLES.items():
        upstream.route(f"/subs/{name}.json", Response.json(body))
