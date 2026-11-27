"""Collect issue 02 contracts over the real service: the POST runs the whole pipeline.

One synchronous POST takes the article through the `ark-article` extension (`article_fetch`,
upstream faked), one budget-managed model call, and the Core `write` boundary into one
summary note under `收件箱/采集/`; the entry links it via `note_path`. Every failure
(extraction, model, note write, missing extension) keeps the entry with its concrete
reason and never creates or shows a fake summary. The article's own canonical link is the
source identity, so a short link and its canonical land on one record and one note.
"""

import hashlib
import json
import subprocess
from datetime import datetime

import httpx
import pytest
import yaml
from ark_testkit import FakeUpstream, Response

ENTRIES = "/v1/plugins/collect/entries"
COLLECT_DIR = "Ark 工作区/collect"
NOTES_DIR = "收件箱/采集"

CANONICAL = "https://blog.example.com/blog/python-tips"
SHORT_LINK = "https://blog.example.com/blog/python-tips?utm_source=rss#top"
# The canonical identity names the entry id and the note file; the test computes it from
# the documented identity string itself, not from collect's code.
CANONICAL_HASH = hashlib.sha256(CANONICAL.encode("utf-8")).hexdigest()[:12]
NOTE_PATH = f"{NOTES_DIR}/Python tips-{CANONICAL_HASH}.md"
ENTRY_ID = f"c-{CANONICAL_HASH}"

SUMMARY = "虚拟环境把每个项目的依赖与系统解释器隔离开。"
POINTS = ["- **隔离** — 每个项目一个虚拟环境，依赖互不污染。",
          "- **创建** — 按项目单独创建，不装进系统解释器。"]
QUESTIONS = ["- 团队项目如何统一虚拟环境的工具链？", "- 容器与虚拟环境在依赖隔离上的边界在哪？"]
# Issue 09: the model answers {"summary", "note", "tags"} - the note is the template-filled
# body, and this fake one keeps the default 简要摘要 template's three-section shape.
NOTE_BODY = ("## 一句话摘要\n\n" + SUMMARY + "\n\n## 要点\n\n" + "\n".join(POINTS)
             + "\n\n## 值得追问的问题\n\n" + "\n".join(QUESTIONS))
MODEL_REPLY = json.dumps(
    {"summary": SUMMARY, "note": NOTE_BODY, "tags": ["python", "环境配置"]},
    ensure_ascii=False)

ARTICLE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Python tips | Example Blog</title>
<meta property="og:title" content="Python tips">
<meta name="author" content="Alice Zhang">
<meta property="article:published_time" content="2024-03-10T09:30:00+08:00">
<link rel="canonical" href="https://blog.example.com/blog/python-tips">
</head><body><article>
<h1>Python tips</h1>
<p>Virtual environments keep every project's dependencies apart from the others. Create
one per project and never install packages into the system interpreter, so the global
site-packages stay clean and reproducible.</p>
<p>Activate the environment before running the project, so its tools resolve inside it.</p>
</article></body></html>"""

LOGIN_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>登录 | 会员中心</title></head><body>
<form action="/login" method="post"><h1>请登录后查看</h1>
<input type="text" name="user"><input type="password" name="pwd"><button>登录</button></form>
</body></html>"""

HOME_HTML = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>Example</title></head><body>
<h1>Welcome</h1><ul><li><a href="/p1">Post one</a></li><li><a href="/p2">Post two</a></li></ul></body></html>"""

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake.route("/blog/python-tips", Response.html(ARTICLE_HTML))
        fake.route("/members/secret", Response.html(LOGIN_HTML))
        fake.route("/", Response.html(HOME_HTML))
        fake.route("/private", Response(403, b"forbidden"))
        yield fake


def start_collect(start_serve, fake_model, upstream, files=None):
    return start_serve(
        toml='extensions = ["ark-article"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + f"ARK_ARTICLE_UPSTREAM={upstream.url}\n",
        files=files or {},
    )


def commit_count(server):
    """Ark's commits that did work, ignoring the schedule's own progress note.

    The collect plugin registers a minute-level schedule and commits `scheduler.md` when it
    ticks. Counting `rev-list --count` therefore reports two snapshots for one submission
    whenever a scan happens to land inside the window - a timing accident, not a second write
    of the entry. A snapshot touching only a `scheduler.md` is progress, not work.
    """
    out = subprocess.check_output(
        ["git", "-c", "core.quotepath=off", "log", "--format=%H%x09%s", "--name-only"],
        cwd=server.vault, text=True, encoding="utf-8")
    total, files = 0, []
    for line in out.splitlines():
        sha, tab, subject = line.partition("\t")
        if tab and len(sha) == 40:
            if files and not (len(files) == 1 and files[0].endswith("/scheduler.md")):
                total += 1
            files = []
        elif line:
            files.append(line)
    if files and not (len(files) == 1 and files[0].endswith("/scheduler.md")):
        total += 1
    return total


def split_note(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end])), "\n".join(lines[end + 1:])


def notes(server):
    directory = server.vault / NOTES_DIR
    return sorted(p.name for p in directory.glob("*.md")) if directory.is_dir() else []


def test_submit_processes_the_article_into_one_linked_summary_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        response = http.post(ENTRIES, json={"url": SHORT_LINK})
        assert response.status_code == 200
        result = response.json()
        entry = result["entry"]
        created = result["created"] is True
        terminal = (entry["status"], entry["error"], entry["summary"])
        entry_url, entry_title = entry["url"], entry["title"]
        note_path, entry_path, entry_id = entry["note_path"], entry["path"], entry["id"]
        delta = commit_count(server) - before
        note_text = (server.vault / note_path).read_text(encoding="utf-8")
        props, body = split_note(note_text)
        entry_props, entry_body = split_note((server.vault / entry_path).read_text(encoding="utf-8"))
        listed = http.get(ENTRIES).json()["entries"]
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        reloaded = http.get(ENTRIES).json()["entries"]
    assert created
    assert terminal == ("success", None, SUMMARY)
    assert entry_url == CANONICAL  # the article's own canonical link is the identity
    assert entry_title == "Python tips"  # the extracted title, not the link slug
    assert note_path == NOTE_PATH and entry_path == f"{COLLECT_DIR}/{ENTRY_ID}.md" and entry_id == ENTRY_ID
    assert delta == 1  # entry claim, summary note and terminal update are one snapshot
    assert props["source"] == CANONICAL and props["type"] == "article"
    assert props["author"] == "Alice Zhang" and props["published"] == "2024-03-10T09:30:00+08:00"
    assert props["collected"] == datetime.now().astimezone().date().isoformat()
    assert props["tags"] == ["python", "环境配置"]
    assert "## 一句话摘要" in body and SUMMARY in body and "## 要点" in body and "## 值得追问的问题" in body
    assert entry_props["status"] == "success" and entry_props["note_path"] == NOTE_PATH
    assert entry_props["summary"] == SUMMARY and entry_props["error"] is None
    assert entry_props["template"] == "简要摘要"  # issue 09: the default template rides the record
    assert entry_body.strip() == ""  # the entry stays frontmatter-only; the summary lives in the note
    assert [item["id"] for item in listed] == [ENTRY_ID] and listed[0]["note_path"] == NOTE_PATH
    assert notes(server) == [NOTE_PATH.split("/", 2)[2]]
    assert len(fake_model.requests) == 1  # exactly one model call for the whole submission
    assert [item["id"] for item in reloaded] == [ENTRY_ID] and reloaded[0]["status"] == "success"
    assert (server.vault / note_path).is_file()
    assert save_manifest({
        "created": created, "status": terminal[0], "error": terminal[1], "summary": terminal[2],
        "url_is_canonical": entry_url == CANONICAL, "title": entry_title,
        "note_path": note_path, "entry_id": entry_id, "commit_delta": delta,
        "note_source": props["source"], "note_type": props["type"], "note_tags": props["tags"],
        "note_sections": [name for name in ("## 一句话摘要", "## 要点", "## 值得追问的问题") if name in body],
        "model_calls": len(fake_model.requests), "note_files": notes(server),
        "reloaded_status": reloaded[0]["status"], "note_survives_reload": (server.vault / note_path).is_file(),
    }) == {
        "created": True, "status": "success", "error": None, "summary": SUMMARY,
        "url_is_canonical": True, "title": "Python tips",
        "note_path": NOTE_PATH, "entry_id": ENTRY_ID, "commit_delta": 1,
        "note_source": CANONICAL, "note_type": "article", "note_tags": ["python", "环境配置"],
        "note_sections": ["## 一句话摘要", "## 要点", "## 值得追问的问题"],
        "model_calls": 1, "note_files": [NOTE_PATH.split("/", 2)[2]],
        "reloaded_status": "success", "note_survives_reload": True,
    }


def test_short_link_and_canonical_link_locate_one_record_and_one_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        first = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        assert first["created"] is True and first["entry"]["status"] == "success"
        commits_after_first = commit_count(server)
        via_canonical = http.post(ENTRIES, json={"url": CANONICAL}).json()
        via_short_again = http.post(ENTRIES, json={"url": "https://blog.example.com/blog/python-tips?fbclid=AbC"}).json()
        listed = http.get(ENTRIES).json()["entries"]
        delta = commit_count(server) - commits_after_first
    located_same = [result["created"] is False and result["entry"]["id"] == ENTRY_ID
                    for result in (via_canonical, via_short_again)]
    assert all(located_same)
    assert len(listed) == 1 and listed[0]["id"] == ENTRY_ID
    assert delta == 0  # located submissions write nothing and call the model never again
    assert len(fake_model.requests) == 1
    assert notes(server) == [NOTE_PATH.split("/", 2)[2]]
    assert save_manifest({
        "located_same_id": located_same, "entry_count": len(listed), "commit_delta_of_duplicates": delta,
        "model_calls": len(fake_model.requests), "note_files": notes(server),
    }) == {
        "located_same_id": [True, True], "entry_count": 1, "commit_delta_of_duplicates": 0,
        "model_calls": 1, "note_files": [NOTE_PATH.split("/", 2)[2]],
    }


def test_extraction_failures_keep_the_entry_with_its_reason_and_no_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY  # must never be reached: the fetch fails first
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        cases = {
            "login_wall": ("https://blog.example.com/members/secret", "需要登录"),
            "not_an_article": ("https://blog.example.com/", "不是文章页"),
            "http_403": ("https://blog.example.com/private", "HTTP 403"),
        }
        outcomes = {}
        for name, (link, _marker) in cases.items():
            result = http.post(ENTRIES, json={"url": link}).json()
            outcomes[name] = {"status": result["entry"]["status"], "error": result["entry"]["error"],
                              "created": result["created"], "url": result["entry"]["url"],
                              "note_path": result["entry"]["note_path"], "summary": result["entry"]["summary"],
                              "id": result["entry"]["id"]}
        repeat = http.post(ENTRIES, json={"url": "https://blog.example.com/members/secret?utm_source=mail"}).json()
        listed = http.get(ENTRIES).json()["entries"]
    for name, outcome in outcomes.items():
        assert outcome["status"] == "failed" and outcome["created"] is True
        assert cases[name][1] in outcome["error"]
        assert outcome["note_path"] is None and outcome["summary"] is None
    assert outcomes["http_403"]["url"] == "https://blog.example.com/private"  # verbatim: no canonical was learned
    assert repeat["created"] is False and repeat["entry"]["id"] == outcomes["login_wall"]["id"]
    assert len(listed) == 3 and all(item["status"] == "failed" for item in listed)
    assert notes(server) == []  # no note, no fake summary
    assert len(fake_model.requests) == 0  # the model is never called for an unreadable page
    assert save_manifest({
        "statuses": {name: outcome["status"] for name, outcome in outcomes.items()},
        "reasons": {name: outcome["error"] for name, outcome in outcomes.items()},
        "repeat_located": repeat["created"] is False, "entry_count": len(listed),
        "note_files": notes(server), "model_calls": len(fake_model.requests),
    }) == {
        "statuses": {name: "failed" for name in cases},
        "reasons": {name: outcomes[name]["error"] for name in cases},
        "repeat_located": True, "entry_count": 3, "note_files": [], "model_calls": 0,
    }


def test_note_write_failure_keeps_the_entry_with_its_reason(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = MODEL_REPLY
    existing = "pre-existing note content, not collect's"
    server = start_collect(start_serve, fake_model, upstream, files={NOTE_PATH: existing})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry = result["entry"]
        listed = http.get(ENTRIES).json()["entries"]
    assert result["created"] is True
    assert entry["status"] == "failed"
    assert "摘要笔记写入失败" in entry["error"] and "note already exists" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == CANONICAL  # the fetch succeeded, so the canonical identity is kept
    assert (server.vault / NOTE_PATH).read_text(encoding="utf-8") == existing  # never overwritten
    assert [item["id"] for item in listed] == [entry["id"]] and listed[0]["status"] == "failed"
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "note_path": entry["note_path"],
        "preexisting_kept": (server.vault / NOTE_PATH).read_text(encoding="utf-8") == existing,
    }) == {
        "status": "failed",
        "error": f"摘要笔记写入失败：note already exists: {NOTE_PATH}",
        "note_path": None, "preexisting_kept": True,
    }


def test_missing_extension_leaves_a_failed_entry_with_the_reason(start_serve, fake_model, save_manifest):
    server = start_serve(toml="[plugins]\nenabled = [\"collect\"]\n" + CORE_TOML.format(api_base=fake_model.api_base),
                         env=ENV)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry = result["entry"]
        listed = http.get(ENTRIES).json()["entries"]
    assert result["created"] is True
    assert entry["status"] == "failed"
    assert "文章采集扩展未启用" in entry["error"] and "article_fetch" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == SHORT_LINK  # verbatim: the extension never answered
    assert [item["id"] for item in listed] == [entry["id"]]
    assert notes(server) == []
    assert len(fake_model.requests) == 0
    assert save_manifest({
        "status": entry["status"], "error": entry["error"], "url": entry["url"], "note_files": notes(server),
    }) == {
        "status": "failed",
        "error": "文章采集扩展未启用：ark-article 扩展没有提供 article_fetch 工具",
        "url": SHORT_LINK, "note_files": [],
    }


def test_model_failure_keeps_the_entry_with_its_reason_and_no_note(start_serve, fake_model, upstream, save_manifest):
    fake_model.status = 500
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry = result["entry"]
    assert result["created"] is True
    assert entry["status"] == "failed"
    assert "摘要生成失败" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["url"] == CANONICAL  # the fetch succeeded before the model failed
    assert notes(server) == []
    assert save_manifest({
        "status": entry["status"], "failed_because": "摘要生成失败" in entry["error"],
        "url_is_canonical": entry["url"] == CANONICAL, "note_files": notes(server),
    }) == {"status": "failed", "failed_because": True, "url_is_canonical": True, "note_files": []}
