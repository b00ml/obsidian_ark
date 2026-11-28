"""`<think>` purification at the three structured consumers, over a real `ark serve`.

Reasoning models (DeepSeek-R1, QwQ) sometimes wrap the useful reply in
`<think>...</think>` right in the text. All three places that then read the
text — the checkpoint organiser, Core's memory extraction, and a plugin's
`ctx.llm` — must see the answer, never the monologue. Each scenario scripts
the fake model's reply *with* the think block and asserts the outcome still
lands.

Layered on purpose: current LiteLLM already lifts `<think>` into
`reasoning_content` for OpenAI-compatible replies, so part of the scrubbing
happens below Ark. The shared sanitizer (`ark_core.thinking`, wired at every
consumer) keeps the guarantee Ark's own — these tests pin the user-visible
outcome, `packages/ark-core/tests/test_thinking.py` pins its rules.
"""

import json

import httpx

from test_confirmation import ENV, events
from test_operation_isolation_serve import mcp

CHECKPOINT_TOML = """[model]
chat = "openai/fake-chat"
chat_api_base = "{api_base}"
extract = "openai/fake-extract"
extract_api_base = "{api_base}"

[budget.agent]
session_tokens = 100000
daily_tokens = 100000

[budget.extract]
daily_tokens = 100000
"""

ORGANISED = {"thread": "deep-review", "state_patch": {"下一步": "- 继续验收测试"}}
CANDIDATE = {"text": "用户偏好深色主题。", "kind": "preference", "quote": "我偏好深色主题"}
MONOLOGUE = "先数一数五段够不够……这条是内心独白"


def start(start_serve, fake_model, toml, chat_script, extract_script=None):
    fake_model.route("fake-chat", chat_script)
    if extract_script is not None:
        fake_model.route("fake-extract", extract_script)
    return start_serve(toml=toml.format(api_base=fake_model.api_base), env=ENV)


def one_turn(server, session_id, text):
    body = {
        "model": "ark",
        "stream": True,
        "messages": [{"role": "user", "content": text}],
        "ark": {"session_id": session_id},
    }
    with httpx.Client(headers=server.headers, timeout=60) as client:
        with client.stream("POST", f"{server.base}/v1/chat/completions", json=body) as response:
            assert response.status_code == 200
            list(events(response))


def test_checkpoint_organising_and_extraction_survive_think_wrapped_replies(start_serve, fake_model):
    """Session end runs two model calls on the extract model; both carry think blocks here."""
    extract_script = [
        {"think": MONOLOGUE, "content": json.dumps(ORGANISED, ensure_ascii=False)},
        {"think": "逐条对照摘录，只要长期偏好……", "content": json.dumps([CANDIDATE], ensure_ascii=False)},
    ]
    server = start(start_serve, fake_model, CHECKPOINT_TOML, [{"content": "收到，已记下偏好。"}], extract_script)

    one_turn(server, "think-session", "我偏好深色主题。")
    with httpx.Client(headers=server.headers, timeout=60) as client:
        end = client.post(f"{server.base}/v1/sessions/think-session/end").json()

    assert end["status"] == "saved", end
    assert end["thread"] == "deep-review"
    assert end["extract_result"]["status"] == "done", end

    thread_text = (server.vault / "ark" / "threads" / "deep-review.md").read_text(encoding="utf-8")
    memory_text = "".join(f.read_text(encoding="utf-8") for f in (server.vault / "ark" / "memory").glob("*.md"))
    assert MONOLOGUE not in thread_text and MONOLOGUE not in memory_text
    assert "继续验收测试" in thread_text
    assert "用户偏好深色主题。" in memory_text
    # The organising reply reached the model that was supposed to see it: exactly two calls.
    assert [r["model"] for r in fake_model.requests if r["model"] == "fake-extract"] == [
        "fake-extract",
        "fake-extract",
    ]


def test_plugin_ctx_llm_gets_clean_text_when_the_reply_carries_a_think_block(start_serve, fake_model):
    """tasks_plan_tasks parses the plan JSON; the monologue never reaches the plugin or the tasks."""
    plan = json.dumps(
        {"tasks": [{"title": "验收 think 净化", "description": "一段正文"}]},
        ensure_ascii=False,
    )
    toml = (
        '[model]\nchat = "openai/fake-chat"\nchat_api_base = "{api_base}"\n\n'
        "[budget.agent]\nsession_tokens = 100000\ndaily_tokens = 100000\n\n"
        '[plugins]\nenabled = ["tasks"]\n'
    )
    server = start(start_serve, fake_model, toml, [{"think": MONOLOGUE, "content": plan}])

    result = mcp(server, "tasks_plan_tasks", {"goal": "给净化写验收"}, timeout=60)

    assert not result.is_error, result.content[0].text
    tasks = json.loads(result.content[0].text)["tasks"]
    assert [t["title"] for t in tasks] == ["验收 think 净化"]
    created = "".join(
        (server.vault / record["path"]).read_text(encoding="utf-8") for record in tasks
    )
    assert MONOLOGUE not in created
    # One non-streaming model call for the plan, answered by the fake-chat route.
    assert [r["model"] for r in fake_model.requests] == ["fake-chat"]
