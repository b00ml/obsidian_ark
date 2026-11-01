"""Extensions behind Core's one endpoint: a host configures `ark-core` only and still gets their tools."""

import json

import pytest
from ark_testkit import FakeUpstream, Response

PAGE = "/blog/venv"
BODY = [
    "Virtual environments keep every project's dependencies apart from the others.",
    "Create one per project and never install packages into the system interpreter.",
    "When a project is finished the environment can be deleted without touching anything else.",
]
HTML = (
    '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>Venv tips | Blog</title></head><body>'
    "<article><h1>Venv tips</h1>" + "".join(f"<p>{p}</p>" for p in BODY) + "</article></body></html>"
)


@pytest.fixture
def upstream():
    with FakeUpstream() as fake:
        fake.route(PAGE, Response.html(HTML))
        yield fake


def test_extension_tools_are_listed_and_called_through_core(start_ark, upstream):
    ark = start_ark(
        core_toml='extensions = ["ark-article"]\n',
        env=f"ARK_ARTICLE_UPSTREAM={upstream.url}\n",
    )

    names = {t.name for t in ark.tools()}
    assert "article_fetch" in names
    assert "search" in names  # Core's own tools are still there

    result = json.loads(ark.text("article_fetch", url="https://blog.example.com" + PAGE))
    assert BODY[0] in result["markdown"]
    assert [r.path for r in upstream.requests] == [PAGE]


def test_extension_does_not_see_core_secrets(start_ark, upstream):
    ark = start_ark(
        core_toml='extensions = ["ark-article"]\n',
        env=f"ARK_ARTICLE_UPSTREAM={upstream.url}\nOPENAI_API_KEY=sk-secret\n",
    )
    ark.text("article_fetch", url="https://blog.example.com" + PAGE)

    assert [r.path for r in upstream.requests] == [PAGE]
    assert "sk-secret" not in json.dumps([r.headers for r in upstream.requests])


def test_unknown_extension_is_skipped_and_core_still_serves(start_ark):
    ark = start_ark(core_toml='extensions = ["ark-nope"]\n')

    assert "search" in {t.name for t in ark.tools()}
    assert "ark-nope" in ark.log.read_text(encoding="utf-8", errors="replace")


def test_no_extensions_configured_publishes_only_core_tools(start_ark):
    ark = start_ark()

    names = {t.name for t in ark.tools()}
    assert "article_fetch" not in names
    assert "bili_meta" not in names


def test_extension_error_comes_back_as_a_tool_error(start_ark, upstream):
    ark = start_ark(core_toml='extensions = ["ark-article"]\n', env=f"ARK_ARTICLE_UPSTREAM={upstream.url}\n")

    result = ark.call("article_fetch", url="https://blog.example.com/missing")

    assert result.is_error
