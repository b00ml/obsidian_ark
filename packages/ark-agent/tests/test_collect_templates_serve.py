"""Collect issue 09 contracts over the real service: note templates and their pipeline.

Templates live in the reserved folder `<data_dir>/collect/模板/` - vault-visible, user
editable - and a fresh or empty folder is preset with the two defaults (简要摘要 carries
the historical three-section shape, 详细学习笔记 the user-accepted detailed shape). The
seeding is idempotent: any template file inside the folder means the user's curation
stands, so nothing is ever overwritten and a no-write request lands no snapshot.
`GET /templates` lists the usable ones (name-sorted, description from frontmatter);
`POST /entries` takes an optional `template` (default 简要摘要) that is recorded on the
entry's frontmatter and rides every later retry; a template still missing at generation
time - the folder holds other files, so a deleted default stays deleted - fails the
entry with the concrete reason instead of silently falling back. One model call fills
the chosen template and answers `{"summary", "note", "tags"}`: the note body is the
template's product, the entry keeps its one-line summary, the summary note keeps its
six frontmatter fields. The 模板/ subtree is never an entry and never a problem.
"""

import hashlib
import json

import httpx
import pytest
import yaml
from ark_testkit import FakeUpstream, Response
from conftest import work_commits

ENTRIES = "/v1/plugins/collect/entries"
TEMPLATES = "/v1/plugins/collect/templates"
COLLECT_DIR = "Ark 工作区/collect"
TEMPLATES_DIR = f"{COLLECT_DIR}/模板"
NOTES_DIR = "收件箱/采集"

CANONICAL = "https://blog.example.com/blog/python-tips"
SHORT_LINK = "https://blog.example.com/blog/python-tips?utm_source=rss#top"
CANONICAL_HASH = hashlib.sha256(CANONICAL.encode("utf-8")).hexdigest()[:12]
ENTRY_ID = f"c-{CANONICAL_HASH}"

SUMMARY = "虚拟环境把每个项目的依赖与系统解释器隔离开。"
NOTE_BODY = ("## 一句话摘要\n\n" + SUMMARY + "\n\n## 要点\n\n- **隔离** — 每个项目一个虚拟环境。"
             + "\n\n## 值得追问的问题\n\n- 容器与虚拟环境的边界在哪？")
DEFAULT_REPLY = json.dumps({"summary": SUMMARY, "note": NOTE_BODY, "tags": ["python", "环境配置"]},
                           ensure_ascii=False)

DETAILED_NOTE = ("链接 https://blog.example.com/blog/python-tips\n\n# 一句话核心\n\n"
                 "虚拟环境隔离项目依赖。\n\n## 视频定位\n\n知识讲解：面向 Python 新手。\n")
DETAILED_REPLY = json.dumps({"summary": SUMMARY, "note": DETAILED_NOTE, "tags": ["python", "环境配置"]},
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

# A user-authored template seeded before the server starts: the folder is not empty, so
# the defaults must not be written and this file must be the folder's whole content.
CUSTOM_TEMPLATE = ("---\ndescription: 自定义模板说明\n---\n\n链接 {{source}}，标题 {{title}}。\n\n"
                   "<!-- 按素材填写一节小结。 -->\n")

CORE_TOML = (
    '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
    "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n"
)
ENV = "OPENAI_API_KEY=sk-test\n"


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake.route("/blog/python-tips", Response.html(ARTICLE_HTML))
        yield fake


def start_collect(start_serve, fake_model, upstream, files=None):
    return start_serve(
        toml='extensions = ["ark-article"]\n[plugins]\nenabled = ["collect"]\n'
             + CORE_TOML.format(api_base=fake_model.api_base),
        env=ENV + f"ARK_ARTICLE_UPSTREAM={upstream.url}\n",
        files=files or {},
    )


def commit_count(server):
    """Work snapshots, not the schedule's own progress ticks (see `work_commits`)."""
    return work_commits(server.vault)


def split_note(text):
    lines = text.splitlines()
    end = next(i for i, line in enumerate(lines[1:], 1) if line.strip() == "---")
    return yaml.safe_load("\n".join(lines[1:end])), "\n".join(lines[end + 1:])


def prompts(fake_model):
    """The user prompts of every model call, in order."""
    return [request["messages"][1]["content"] for request in fake_model.requests]


def test_get_templates_presets_the_default_folder_once_and_lists_them(start_serve, fake_model, upstream,
                                                                      save_manifest):
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        first = http.get(TEMPLATES).json()
        seeded_delta = commit_count(server) - before
        on_disk = {p.name: p.read_text(encoding="utf-8") for p in (server.vault / TEMPLATES_DIR).glob("*.md")}
        listed = http.get(ENTRIES).json()
        again_delta = commit_count(server) - before
        after_restart = http.get(TEMPLATES).json()
        final_delta = commit_count(server) - before
    names = [item["name"] for item in first["templates"]]
    assert names == ["简要摘要", "详细学习笔记"]  # name-sorted; both defaults present
    assert first["templates"][0]["description"] == "快速留档：一句话摘要、要点与追问"
    assert first["templates"][1]["description"] == "详细学习笔记：定位、内容拆解与值得记的句子"
    assert seeded_delta == 1  # the two presets are the request's one snapshot
    assert set(on_disk) == {"简要摘要.md", "详细学习笔记.md"}
    assert on_disk["简要摘要.md"].startswith("---\ndescription:")  # frontmatter + body format
    assert "## 一句话摘要" in on_disk["简要摘要.md"] and "## 要点" in on_disk["简要摘要.md"]
    assert "{{source}}" in on_disk["详细学习笔记.md"]  # the placeholders ride the file verbatim
    assert listed["entries"] == [] and listed["problems"] == []  # 模板/ is never an entry or a problem
    assert again_delta == seeded_delta  # the second GET writes nothing: no snapshot
    assert after_restart == first  # idempotent across a restart
    assert final_delta == seeded_delta  # ...and still no new commit
    assert save_manifest({
        "names": names, "seeded_delta": seeded_delta, "reload_delta": final_delta - seeded_delta,
        "listed_as_entries_or_problems": listed["entries"] != [] or listed["problems"] != [],
    }) == {"names": ["简要摘要", "详细学习笔记"], "seeded_delta": 1, "reload_delta": 0,
           "listed_as_entries_or_problems": False}


def test_user_edited_templates_survive_and_a_broken_file_is_skipped(start_serve, fake_model, upstream,
                                                                    save_manifest):
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        assert [item["name"] for item in http.get(TEMPLATES).json()["templates"]] == ["简要摘要", "详细学习笔记"]
    # the user edits one preset and drops in a broken file (frontmatter only, no body)
    preset = server.vault / TEMPLATES_DIR / "简要摘要.md"
    preset.write_text("---\ndescription: 我自己的快速摘要\n---\n\n## 我的一句话\n\n<!-- 自己写。 -->\n",
                      encoding="utf-8")
    (server.vault / TEMPLATES_DIR / "半成品.md").write_text("---\ntitle: 还没写\n", encoding="utf-8")
    (server.vault / TEMPLATES_DIR / "嵌套").mkdir()
    (server.vault / TEMPLATES_DIR / "嵌套" / "子页.md").write_text("---\n---\n\n子目录不是模板。\n",
                                                                  encoding="utf-8")
    server.restart()
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        before = commit_count(server)
        listed = http.get(TEMPLATES).json()
        delta = commit_count(server) - before
        entries = http.get(ENTRIES).json()
    assert listed == {"templates": [{"name": "简要摘要", "description": "我自己的快速摘要"},
                                    {"name": "详细学习笔记", "description":
                                     "详细学习笔记：定位、内容拆解与值得记的句子"}]}
    assert preset.read_text(encoding="utf-8").startswith("---\ndescription: 我自己的快速摘要")  # never overwritten
    assert delta == 0  # the listing itself wrote nothing: the folder is the user's now
    assert entries["entries"] == [] and entries["problems"] == []  # broken/nested files stay out of the library
    assert save_manifest({
        "names": [item["name"] for item in listed["templates"]], "edit_kept": True,
        "broken_skipped": all(item["name"] != "半成品" for item in listed["templates"]),
        "nested_skipped": all(item["name"] != "子页" for item in listed["templates"]),
        "library_quiet": entries["entries"] == [] and entries["problems"] == [],
    }) == {"names": ["简要摘要", "详细学习笔记"], "edit_kept": True, "broken_skipped": True,
           "nested_skipped": True, "library_quiet": True}


def test_post_without_template_uses_the_default_and_records_it(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = DEFAULT_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK}).json()
        entry = result["entry"]
        entry_props, _ = split_note((server.vault / entry["path"]).read_text(encoding="utf-8"))
    assert result["created"] is True and entry["status"] == "success"
    assert entry["template"] == "简要摘要" and entry_props["template"] == "简要摘要"
    assert entry["summary"] == SUMMARY and entry["note_path"] is not None
    # the prompt carried the preset 简要摘要 body plus the metadata lines
    prompt = prompts(fake_model)[0]
    assert "笔记模板「简要摘要」" in prompt and "## 一句话摘要" in prompt
    assert "标题：Python tips" in prompt and "作者：Alice Zhang" in prompt  # the metadata rides alongside
    assert "正文：" in prompt  # the fetched markdown rides as the material
    assert "{{source}}" not in prompt and "{{title}}" not in prompt
    assert save_manifest({
        "template": entry["template"], "status": entry["status"],
        "prompt_carries_template": "## 一句话摘要" in prompt,
        "placeholders_filled": "{{source}}" not in prompt and "{{title}}" not in prompt,
    }) == {"template": "简要摘要", "status": "success", "prompt_carries_template": True,
           "placeholders_filled": True}


def test_post_with_a_chosen_template_generates_its_note_shape(start_serve, fake_model, upstream, save_manifest):
    fake_model.content = DETAILED_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK, "template": "详细学习笔记"}).json()
        entry = result["entry"]
        note_props, body = split_note((server.vault / entry["note_path"]).read_text(encoding="utf-8"))
        entry_props, _ = split_note((server.vault / entry["path"]).read_text(encoding="utf-8"))
        listed = http.get(ENTRIES).json()["entries"]
    assert result["created"] is True and entry["status"] == "success"
    assert entry["template"] == "详细学习笔记" and entry_props["template"] == "详细学习笔记"
    assert entry["summary"] == SUMMARY  # the card's one-line summary still lands on the entry
    # the note body is the model's template-filled answer (the file keeps one trailing newline)
    assert body == "\n" + DETAILED_NOTE.strip()
    assert note_props["source"] == CANONICAL and note_props["type"] == "article"
    assert note_props["author"] == "Alice Zhang" and note_props["tags"] == ["python", "环境配置"]
    assert note_props["published"] == "2024-03-10T09:30:00+08:00" and note_props["collected"]
    prompt = prompts(fake_model)[0]
    assert "笔记模板「详细学习笔记」" in prompt and "# 一句话核心" in prompt and "## 视频定位" in prompt
    assert f"链接 {CANONICAL}" in prompt  # {{source}} mechanically replaced inside the template
    assert "{{source}}" not in prompt and "{{title}}" not in prompt
    assert [item["template"] for item in listed] == ["详细学习笔记"]
    assert save_manifest({
        "template": entry["template"], "status": entry["status"], "summary": entry["summary"],
        "note_body_is_model_note": body == "\n" + DETAILED_NOTE.strip(),
        "note_source": note_props["source"], "note_type": note_props["type"],
        "template_in_list": listed[0]["template"],
    }) == {"template": "详细学习笔记", "status": "success", "summary": SUMMARY,
           "note_body_is_model_note": body == "\n" + DETAILED_NOTE.strip(),
           "note_source": CANONICAL, "note_type": "article",
           "template_in_list": "详细学习笔记"}


def test_missing_template_fails_honestly_and_retry_keeps_failing(start_serve, fake_model, upstream,
                                                                  save_manifest):
    fake_model.content = DEFAULT_REPLY  # must never be reached: the template is missing
    server = start_collect(start_serve, fake_model, upstream,
                           files={f"{TEMPLATES_DIR}/自定义.md": CUSTOM_TEMPLATE})
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        result = http.post(ENTRIES, json={"url": SHORT_LINK, "template": "简要摘要"}).json()
        entry = result["entry"]
        listed = http.get(TEMPLATES).json()["templates"]
        retry = http.patch(ENTRIES, json={"id": entry["id"], "action": "retry"}).json()
        retried = retry["entry"]
    assert result["created"] is True and entry["status"] == "failed"
    assert "笔记模板缺失" in entry["error"] and "简要摘要" in entry["error"]
    assert entry["note_path"] is None and entry["summary"] is None
    assert entry["template"] == "简要摘要"  # the choice is recorded even though it failed
    assert [item["name"] for item in listed] == ["自定义"]  # the folder is not empty: no re-seed
    assert retried["status"] == "failed" and "笔记模板缺失" in retried["error"]  # retry沿用, still honest
    assert len(fake_model.requests) == 0  # no model call is spent without a template
    assert save_manifest({
        "status": entry["status"], "error_has_missing": "笔记模板缺失" in entry["error"],
        "template_recorded": entry["template"], "listed": [item["name"] for item in listed],
        "retry_status": retried["status"], "model_calls": len(fake_model.requests),
    }) == {"status": "failed", "error_has_missing": True, "template_recorded": "简要摘要",
           "listed": ["自定义"], "retry_status": "failed", "model_calls": 0}


def test_retry_rides_the_entry_recorded_template(start_serve, fake_model, upstream, save_manifest):
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        fake_model.status = 500  # the first processing fails at the model call
        first = http.post(ENTRIES, json={"url": SHORT_LINK, "template": "详细学习笔记"}).json()
        assert first["entry"]["status"] == "failed"
        fake_model.status = 200
        fake_model.content = DETAILED_REPLY
        retry = http.patch(ENTRIES, json={"id": first["entry"]["id"], "action": "retry"}).json()
        entry = retry["entry"]
    assert entry["status"] == "success" and entry["template"] == "详细学习笔记"  # the retry沿用
    assert len(fake_model.requests) >= 2  # litellm's own retries of the failing call ride the first
    assert "笔记模板「详细学习笔记」" in prompts(fake_model)[-1]  # the retry's call filled the same template
    assert "# 一句话核心" in prompts(fake_model)[-1]
    assert save_manifest({
        "retry_status": entry["status"], "template": entry["template"],
        "retry_prompt_carries_template": "# 一句话核心" in prompts(fake_model)[1],
    }) == {"retry_status": "success", "template": "详细学习笔记",
           "retry_prompt_carries_template": "# 一句话核心" in prompts(fake_model)[-1]}


def test_template_refusals_follow_the_submission_conventions(start_serve, fake_model, upstream):
    fake_model.content = DEFAULT_REPLY
    server = start_collect(start_serve, fake_model, upstream)
    with httpx.Client(base_url=server.base, headers=server.headers, timeout=60) as http:
        blank = http.post(ENTRIES, json={"url": SHORT_LINK, "template": "   "})
        wrong_type = http.post(ENTRIES, json={"url": SHORT_LINK, "template": 123})
        ok_null = http.post(ENTRIES, json={"url": SHORT_LINK, "template": None}).json()
    assert blank.status_code == 400 and "template" in blank.json()["error"]
    assert wrong_type.status_code == 400
    assert ok_null["created"] is True and ok_null["entry"]["template"] == "简要摘要"  # null means default
    assert len(fake_model.requests) == 1  # the refusals never reached the model
